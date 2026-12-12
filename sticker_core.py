#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure helpers for the Sticker Tools Inkscape extensions.

This module deliberately does not import inkex: everything works on numpy
masks, PNG bytes and plain numbers, so it can be unit tested without
Inkscape.  The extensions are responsible for mapping image pixels into
document coordinates.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

POTRACE_GROUP_RE = re.compile(r'<g[^>]*\btransform="([^"]+)"')
POTRACE_PATH_RE = re.compile(r'<path[^>]*?\bd="([^"]+)"')


class TraceError(RuntimeError):
    """Raised when a mask cannot be traced."""


def alpha_mask(image, threshold=128):
    """Boolean mask of the pixels whose alpha is at least ``threshold``."""
    threshold = int(max(1, min(255, int(threshold))))
    alpha = np.asarray(image.getchannel("A"))
    return alpha >= threshold


def background_colour(image, border=2):
    """Median colour of the image border, as (r, g, b)."""
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    height, width = rgb.shape[:2]
    reach = max(1, min(int(border), height // 2, width // 2))
    edge = np.concatenate([
        rgb[:reach].reshape(-1, 3),
        rgb[-reach:].reshape(-1, 3),
        rgb[:, :reach].reshape(-1, 3),
        rgb[:, -reach:].reshape(-1, 3),
    ])
    return np.median(edge, axis=0)


def background_uniformity(image, tolerance=16.0, border=2):
    """Share of border pixels that match the border's median colour."""
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    height, width = rgb.shape[:2]
    reach = max(1, min(int(border), height // 2, width // 2))
    ring = np.concatenate([
        rgb[:reach].reshape(-1, 3),
        rgb[-reach:].reshape(-1, 3),
        rgb[:, :reach].reshape(-1, 3),
        rgb[:, -reach:].reshape(-1, 3),
    ])
    background = background_colour(image, border)
    close = np.abs(ring - background).max(axis=1) <= float(tolerance)
    return float(close.mean())


def _border_connected(mask):
    """Only the parts of ``mask`` that reach the image border."""
    labels, count = ndimage.label(np.asarray(mask, dtype=bool))
    if count == 0:
        return np.zeros(np.asarray(mask).shape, dtype=bool)
    edges = np.concatenate([labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]])
    touching = [label for label in np.unique(edges) if label]
    if not touching:
        return np.zeros(np.asarray(mask).shape, dtype=bool)
    return np.isin(labels, touching)


def shadow_mask(image, tolerance=16.0, border=2, shadow=0.0):
    """Greys near the background colour: the soft shadow under the artwork.

    Only light, almost colourless pixels within reach of the background count,
    so saturated artwork (even its shadows-side edges) is kept.  ``shadow`` is
    0..100: the higher, the darker and less neutral a pixel may be and still
    be removed.
    """
    strength = max(0.0, min(100.0, float(shadow))) / 100.0
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    distance = np.abs(rgb - background_colour(image, border)).max(axis=2)
    high = rgb.max(axis=2).astype(np.float32)
    low = rgb.min(axis=2).astype(np.float32)
    saturation = np.where(high > 0, (high - low) / np.maximum(high, 1.0), 0.0)
    reach = float(tolerance) + 60.0 * strength
    neutral = 0.08 + 0.32 * strength
    return (distance <= reach) & (saturation <= neutral)


def colour_mask(image, tolerance=16.0, border=2, shadow=0.0):
    """Ink mask for an image with a plain background.

    Pixels close to the border colour are background, but only where that
    background is connected to the image border: light areas enclosed by the
    artwork stay part of the sticker.  ``shadow`` also removes the neutral
    shadow that touches the background.
    """
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    background = np.abs(rgb - background_colour(image, border)).max(axis=2) <= float(tolerance)
    if shadow:
        background = background | shadow_mask(image, tolerance, border, shadow)
    background = _border_connected(background)
    return ~background


def image_mask(image, threshold=128, tolerance=16.0, shadow=0.0):
    """Ink mask of an image and how it was found: ("alpha"|"colour", mask).

    Transparent artwork is masked by its alpha channel; an opaque image (a
    JPG, or a PNG with the background baked in) gets the plain background
    removed instead.
    """
    threshold = int(max(1, min(255, int(threshold))))
    if "A" in image.getbands():
        alpha = np.asarray(image.getchannel("A"))
        if float((alpha < threshold).mean()) > 0.005:
            return "alpha", alpha >= threshold
    return "colour", colour_mask(image, tolerance, shadow=shadow)


def smooth_mask(mask, sigma_px):
    """Even out pixel noise along the mask edge (blur and re-threshold)."""
    sigma_px = float(sigma_px)
    mask = np.asarray(mask, dtype=bool)
    if sigma_px <= 0:
        return mask
    blurred = ndimage.gaussian_filter(mask.astype(float), sigma_px)
    return blurred >= 0.5


def fill_internal_holes(mask):
    """Fill transparent holes so that only the outer silhouette is kept."""
    return ndimage.binary_fill_holes(mask)


def dilate_mask(mask, radius_px):
    """Grow ``mask`` by a round radius of ``radius_px`` image pixels.

    Returns ``(dilated, origin_x, origin_y)``.  ``origin_*`` is the position of
    the returned array's (0, 0) inside the input mask, so callers can map
    coordinates back.  A non-positive radius returns the mask unchanged with
    origin (0, 0).
    """
    radius_px = float(radius_px)
    if radius_px <= 0:
        return mask, 0, 0
    pad = int(math.ceil(radius_px)) + 2
    padded = np.pad(np.asarray(mask, dtype=bool), pad, mode="constant",
                    constant_values=False)
    distance = ndimage.distance_transform_edt(~padded)
    return distance <= radius_px, -pad, -pad


def offset_masks(mask, radii):
    """Grow ``mask`` by every radius in ``radii``, sharing one coordinate frame.

    Returns a list of ``(mask, origin_x, origin_y)`` in the same order as the
    radii.  One distance transform serves all of them, and all results share
    the same origin, so their coordinates can be mapped with one transform.
    """
    radii = [max(0.0, float(radius)) for radius in radii]
    largest = max(radii) if radii else 0.0
    if largest <= 0:
        mask = np.asarray(mask, dtype=bool)
        return [(mask, 0, 0) for _ in radii]
    pad = int(math.ceil(largest)) + 2
    padded = np.pad(np.asarray(mask, dtype=bool), pad, mode="constant",
                    constant_values=False)
    distance = ndimage.distance_transform_edt(~padded)
    return [(distance <= radius, -pad, -pad) for radius in radii]


def label_islands(mask, min_area=16):
    """Split a mask into separate shapes (touching pixels stay together)."""
    mask = np.asarray(mask, dtype=bool)
    labels, count = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
    islands = []
    for index in range(1, count + 1):
        region = labels == index
        if int(region.sum()) >= int(min_area):
            islands.append(region)
    return islands


def trace_mask(mask, turdsize=2):
    """Trace a boolean mask with potrace.

    Returns ``(path_data, transform)``: the SVG path written by potrace and the
    SVG transform string it applies to that path.  Together they describe the
    outline in mask pixel coordinates (origin top-left, y down).
    """
    exe = shutil.which("potrace")
    if not exe:
        raise TraceError("potrace is not installed")
    mask = np.asarray(mask, dtype=bool)
    if not mask.any():
        raise TraceError("nothing to trace: the mask is empty")

    # --flat writes all subpaths of one image as a single <path> element.
    args = [exe, "-s", "--flat", "--turdsize", str(int(max(0, turdsize)))]

    with tempfile.TemporaryDirectory(prefix="sticker-trace-") as tmp:
        tmp = Path(tmp)
        bmp = tmp / "mask.bmp"
        out = tmp / "mask.svg"
        # potrace reads a 1-bit BMP and treats black as the foreground.
        Image.fromarray(np.where(mask, 0, 255).astype("uint8")).convert("1").save(bmp)
        result = subprocess.run(
            args + ["-o", str(out), str(bmp)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if result.returncode != 0 or not out.exists():
            raise TraceError(
                "potrace failed: " + result.stderr.decode(errors="replace")[:500]
            )
        text = out.read_text(encoding="utf-8", errors="replace")

    group = POTRACE_GROUP_RE.search(text)
    path = POTRACE_PATH_RE.search(text)
    if not path:
        raise TraceError("potrace returned no path")
    return path.group(1), (group.group(1) if group else None)


def cluster_boxes(boxes):
    """Group ``(left, top, right, bottom)`` boxes that overlap.

    Overlapping boxes are joined transitively; boxes that merely touch along
    an edge stay separate (two stickers side by side).  Returns lists of
    indices, ordered by their first index.
    """
    count = len(boxes)
    parent = list(range(count))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for i in range(count):
        left_a, top_a, right_a, bottom_a = boxes[i]
        for j in range(i + 1, count):
            left_b, top_b, right_b, bottom_b = boxes[j]
            if (left_a < right_b and left_b < right_a
                    and top_a < bottom_b and top_b < bottom_a):
                root_a, root_b = find(i), find(j)
                if root_a != root_b:
                    parent[root_a] = root_b

    groups = {}
    for index in range(count):
        groups.setdefault(find(index), []).append(index)
    return sorted((sorted(group) for group in groups.values()),
                  key=lambda group: group[0])


def _fit(length, size, gap):
    """How many ``size`` items separated by ``gap`` fit into ``length``."""
    if size <= 0:
        return 0
    return int(math.floor((length + gap) / (size + gap) + 1e-9))


def grid_capacity(cell_w, cell_h, avail_w, avail_h, gap_x=0.0, gap_y=0.0,
                  columns=0):
    """How many cells fit on one page: ``(columns, rows, total)``.

    Returns zeros when the cell does not fit at all.
    """
    cell_w, cell_h = float(cell_w), float(cell_h)
    avail_w, avail_h = float(avail_w), float(avail_h)
    gap_x, gap_y = max(0.0, float(gap_x)), max(0.0, float(gap_y))
    if cell_w <= 0 or cell_h <= 0 or avail_w <= 0 or avail_h <= 0:
        return 0, 0, 0
    if cell_w > avail_w or cell_h > avail_h:
        return 0, 0, 0
    max_cols = max(1, _fit(avail_w, cell_w, gap_x))
    max_rows = max(1, _fit(avail_h, cell_h, gap_y))
    columns = int(columns)
    if columns and columns > max_cols:
        return 0, 0, 0
    cols = columns if columns > 0 else max_cols
    return cols, max_rows, cols * max_rows


def pack_pages(sizes, avail_w, avail_h, gap_x=0.0, gap_y=0.0, columns=0,
               rotate=False):
    """Fill pages greedily with exact gaps, skipping what does not fit yet.

    Stickers are packed left to right and wrap into rows.  A sticker that does
    not fit on the current page is deferred, and the following (smaller) ones
    keep filling the remaining space, so pages do not end half empty.  With
    ``rotate`` a sticker may be turned 90 degrees when it only fits that way.
    Every page is centred in the available area.

    Returns pages of ``(index, x, y, width, height, rotated)``; indices refer
    to ``sizes`` and keep their relative order within a page.
    """
    avail_w, avail_h = float(avail_w), float(avail_h)
    gap_x, gap_y = max(0.0, float(gap_x)), max(0.0, float(gap_y))
    columns = int(columns)
    if avail_w <= 0 or avail_h <= 0:
        raise ValueError("The page has no room left inside its margins")
    if not sizes:
        raise ValueError("Nothing to place")

    sizes = [(float(width), float(height)) for width, height in sizes]
    for width, height in sizes:
        if width <= 0 or height <= 0:
            raise ValueError("A sticker has no size")
        fits = width <= avail_w and height <= avail_h
        fits_turned = rotate and height <= avail_w and width <= avail_h
        if not (fits or fits_turned):
            raise ValueError(
                "A sticker is larger than the page area. Reduce the page "
                "margin, the sticker, or use a larger page."
            )

    pages = []
    remaining = list(range(len(sizes)))
    while remaining:
        page = []
        deferred = []
        x = y = 0.0
        row_height = 0.0
        in_row = 0
        for index in remaining:
            width, height = sizes[index]
            orientations = [(width, height, False)]
            if rotate:
                orientations.append((height, width, True))
            chosen = None
            for w, h, turned in orientations:
                wraps = bool(in_row) and (
                    (columns and in_row >= columns)
                    or x + w > avail_w + 1e-9
                )
                place_x = 0.0 if wraps else x
                place_y = y + row_height + gap_y if wraps else y
                if place_x + w > avail_w + 1e-9:
                    continue
                if place_y + h > avail_h + 1e-9:
                    continue
                # prefer: no wrap, no taller row, no needless turning
                grows = bool(in_row) and not wraps and h > row_height + 1e-9
                score = (1 if wraps else 0, 1 if grows else 0,
                         1 if turned else 0)
                if chosen is None or score < chosen[0]:
                    chosen = (score, w, h, turned, place_x, place_y, wraps)
            if chosen is None:
                deferred.append(index)
                continue
            _score, w, h, turned, place_x, place_y, wrapped = chosen
            if wrapped:
                y = place_y
                x = 0.0
                row_height = 0.0
                in_row = 0
            page.append((index, place_x, place_y, w, h, turned))
            x = place_x + w + gap_x
            row_height = max(row_height, h)
            in_row += 1
        if not page:                       # nothing fit: place one anyway
            index = remaining[0]
            width, height = sizes[index]
            page.append((index, 0.0, 0.0, width, height, False))
            remaining = remaining[1:]
        else:
            remaining = deferred

        used_w = max(px + pw for _, px, _, pw, _, _ in page)
        used_h = max(py + ph for _, _, py, _, ph, _ in page)
        offset_x = max(0.0, (avail_w - used_w) / 2.0)
        offset_y = max(0.0, (avail_h - used_h) / 2.0)
        pages.append([
            (index, px + offset_x, py + offset_y, pw, ph, turned)
            for index, px, py, pw, ph, turned in page
        ])
    return pages


def partition_by_area(sizes, parts):
    """Split ``sizes`` (in order) into contiguous groups of similar area.

    Minimises the largest group's total area, so pages end up evenly filled.
    Returns lists of indices.
    """
    count = len(sizes)
    parts = max(1, min(int(parts), count))
    prefix = [0.0]
    for width, height in sizes:
        prefix.append(prefix[-1] + float(width) * float(height))

    infinity = float("inf")
    best = [[infinity] * (count + 1) for _ in range(parts + 1)]
    cut = [[0] * (count + 1) for _ in range(parts + 1)]
    best[0][0] = 0.0
    for groups in range(1, parts + 1):
        for end in range(groups, count + 1):
            choice, choice_start = infinity, groups - 1
            for start in range(groups - 1, end):
                candidate = max(best[groups - 1][start],
                                prefix[end] - prefix[start])
                if candidate < choice:
                    choice, choice_start = candidate, start
            best[groups][end] = choice
            cut[groups][end] = choice_start

    result = []
    end = count
    for groups in range(parts, 0, -1):
        start = cut[groups][end]
        result.append(list(range(start, end)))
        end = start
    result.reverse()
    return result


def pack_layout(sizes, avail_w, avail_h, gap_x=0.0, gap_y=0.0, columns=0,
                rotate=False):
    """Like :func:`pack_pages`, but only the positions per page."""
    return [
        [(px, py, pw, ph) for _, px, py, pw, ph, _ in page]
        for page in pack_pages(sizes, avail_w, avail_h, gap_x, gap_y, columns,
                               rotate)
    ]


def grid_layout(count, size_w, size_h, avail_w, avail_h, gap_x=0.0, gap_y=0.0,
                columns=0, align="center"):
    """Place ``count`` copies of a ``size_w`` x ``size_h`` sticker in a grid.

    Returns ``(positions, columns, rows)`` where every position is the top-left
    corner of a copy, relative to the available area.  Raises ``ValueError``
    when the copies cannot fit.
    """
    count = int(count)
    if count < 1:
        raise ValueError("The number of copies must be at least 1")
    size_w = float(size_w)
    size_h = float(size_h)
    avail_w = float(avail_w)
    avail_h = float(avail_h)
    gap_x = max(0.0, float(gap_x))
    gap_y = max(0.0, float(gap_y))
    if size_w <= 0 or size_h <= 0:
        raise ValueError("The sticker has no size")
    if avail_w <= 0 or avail_h <= 0:
        raise ValueError("The page has no room left inside its margins")
    if size_w > avail_w or size_h > avail_h:
        raise ValueError(
            "The sticker is larger than the page area. Reduce the sticker, "
            "the page margin, or use a larger page."
        )

    max_cols = max(1, _fit(avail_w, size_w, gap_x))
    max_rows = max(1, _fit(avail_h, size_h, gap_y))
    columns = int(columns)
    if columns and columns > max_cols:
        raise ValueError(
            f"{columns} columns do not fit: the page fits {max_cols} "
            f"({avail_w:.1f} mm of room for {size_w:.1f} mm stickers)."
        )
    cols = columns if columns > 0 else max_cols
    rows = int(math.ceil(count / cols))
    if rows > max_rows:
        raise ValueError(
            f"{count} copies need {cols} x {rows} cells, but the page fits "
            f"{cols * max_rows} copies ({cols} columns x {max_rows} rows). "
            "Reduce the copies, spacing or margin, or use a larger page."
        )

    used_w = cols * size_w + (cols - 1) * gap_x
    used_h = rows * size_h + (rows - 1) * gap_y
    if align == "topleft":
        offset_x = offset_y = 0.0
    else:
        offset_x = max(0.0, (avail_w - used_w) / 2.0)
        offset_y = max(0.0, (avail_h - used_h) / 2.0)

    positions = []
    for index in range(count):
        col, row = index % cols, index // cols
        positions.append((
            offset_x + col * (size_w + gap_x),
            offset_y + row * (size_h + gap_y),
        ))
    return positions, cols, rows
