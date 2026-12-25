#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Nesting: place sticker silhouettes at any tilt, keeping a real gap.

Masks are boolean grids at a fixed cell size.  Placement is greedy: the
lowest-left free spot for each sticker over a set of candidate angles, checked
with a cross-correlation.  Rotated and dilated masks are prepared once per run
and their FFTs reused, so trying several placement orders is cheap.
"""

from __future__ import annotations

import time

import numpy as np

try:
    from scipy import ndimage
except ImportError:            # e.g. the Python inside the Inkscape 1.5 AppImage
    ndimage = None

import sticker_np as snp


def rotate_mask(mask, angle_degrees):
    """Rotate a boolean mask, keeping all of it in the result."""
    angle = float(angle_degrees)
    if abs(angle) < 1e-9:
        return mask
    # scipy turns the array the other way round than SVG does on a y-down page
    if ndimage is not None:
        rotated = ndimage.rotate(mask.astype(np.uint8), -angle, reshape=True,
                                 order=0, mode="constant", cval=0)
        return rotated.astype(bool)
    return snp.rotate(mask.astype(bool), -angle, reshape=True).astype(bool)


def _grow(mask, cells):
    """The mask padded by ``cells`` and dilated over that padding."""
    if cells <= 0:
        return mask
    padded = np.pad(mask, cells)
    if ndimage is not None:
        return ndimage.binary_dilation(
            padded, structure=np.ones((3, 3), dtype=bool), iterations=cells)
    return snp.square_dilate(padded, cells)


def _mark(occupied, mask, x, y, cells):
    """Mark a placed silhouette and everything within ``cells`` around it."""
    height, width = mask.shape
    padded = _grow(mask, cells)
    top, left = y - cells, x - cells
    start_y, start_x = max(0, top), max(0, left)
    end_y = min(occupied.shape[0], y + height + cells)
    end_x = min(occupied.shape[1], x + width + cells)
    chunk = padded[start_y - top:end_y - top, start_x - left:end_x - left]
    occupied[start_y:end_y, start_x:end_x] |= chunk


def prepare_masks(masks, angles, cols, rows, gap_cells):
    """Work out every rotated silhouette once (and the FFT of its flip)."""
    raw = []
    for mask in masks:
        entries = []
        for angle in angles:
            rotated = rotate_mask(mask, angle)
            if not rotated.any():
                continue
            height, width = rotated.shape
            if height > rows or width > cols:
                continue
            grown = _grow(rotated, gap_cells)
            entries.append((angle, rotated, grown, height, width))
        raw.append(entries)
    tallest = max((max((entry[3] for entry in entries), default=0)
                   for entries in raw), default=0)
    widest = max((max((entry[4] for entry in entries), default=0)
                  for entries in raw), default=0)
    shape = (rows + tallest - 1, cols + widest - 1)
    prepared = []
    for entries in raw:
        prepared.append([
            entry + (np.fft.rfft2(entry[1][::-1, ::-1].astype(np.float32),
                                  s=shape), shape)
            for entry in entries])
    return prepared


_PARALLEL = {}


def _run_order(order):
    masks, prepared, cell, avail_w, avail_h, gap, angles = _PARALLEL
    return nest_pages([masks[index] for index in order], cell, avail_w,
                      avail_h, gap, angles,
                      prepared=[prepared[index] for index in order])


def run_orders(masks, prepared, cell, avail_w, avail_h, gap, angles, orders,
               workers=1):
    """Run the placement orders, in parallel when it helps."""
    if workers <= 1 or len(orders) <= 1:
        return [_run_order_with(masks, prepared, cell, avail_w, avail_h, gap,
                                angles, order) for order in orders]
    global _PARALLEL
    _PARALLEL = (masks, prepared, cell, avail_w, avail_h, gap, angles)
    import multiprocessing
    try:
        context = multiprocessing.get_context("fork")
    except ValueError:
        return [_run_order_with(masks, prepared, cell, avail_w, avail_h, gap,
                                angles, order) for order in orders]
    with context.Pool(processes=min(workers, len(orders))) as pool:
        return pool.map(_run_order, orders)


def _run_order_with(masks, prepared, cell, avail_w, avail_h, gap, angles,
                    order):
    return nest_pages([masks[index] for index in order], cell, avail_w,
                      avail_h, gap, angles,
                      prepared=[prepared[index] for index in order])


def nest_pages(masks, cell, avail_w, avail_h, gap, angles, prepared=None,
               deadline=None):
    """Place every mask on pages.

    ``masks`` are boolean arrays at ``cell`` user units per pixel, ``angles``
    the candidate tilts for a sticker and ``gap`` the wanted distance between
    silhouettes in user units.

    Returns pages of ``(index, x, y, angle, width, height)`` where ``(x, y)``
    is the top-left of the rotated silhouette and ``width``/``height`` are its
    rotated size, all in the available area's units.
    """
    cell = float(cell)
    cols = int(np.floor(avail_w / cell + 1e-9))
    rows = int(np.floor(avail_h / cell + 1e-9))
    if cols < 1 or rows < 1:
        raise ValueError("The page has no room left inside its margins")
    gap_cells = max(0, int(round(float(gap) / cell)))
    if prepared is None:
        prepared = prepare_masks(masks, angles, cols, rows, gap_cells)

    remaining = list(range(len(masks)))
    pages = []
    while remaining:
        occupied = np.zeros((rows, cols), dtype=bool)
        placed = []
        deferred = []
        for index in remaining:
            if deadline is not None and time.monotonic() > deadline:
                return None
            entries = prepared[index]
            if not entries:
                deferred.append(index)
                continue
            occupied_fft = None
            best = None
            for entry in entries:
                angle, rotated, grown, height, width, kernel_fft, shape = entry
                if (height > rows or width > cols
                        or (grown.shape[0] > rows and gap_cells == 0)):
                    continue
                if occupied_fft is None:
                    occupied_fft = np.fft.rfft2(
                        occupied.astype(np.float32), s=shape)
                overlap = np.fft.irfft2(occupied_fft * kernel_fft, s=shape)
                # the flipped kernel makes this a correlation: its valid part
                # starts one less than the kernel's size
                free = overlap[height - 1:rows, width - 1:cols] < 0.5
                if not free.any():
                    continue
                position = np.argwhere(free)[0]
                key = (int(position[0]), int(position[1]), float(angle))
                if best is None or key < best[0]:
                    best = (key, int(position[1]), int(position[0]), angle,
                            rotated, grown)
            if best is None:
                deferred.append(index)
                continue
            _, x, y, angle, rotated, grown = best[:6]
            _mark(occupied, rotated, x, y, gap_cells)
            placed.append((index, x * cell, y * cell, angle,
                           rotated.shape[1] * cell, rotated.shape[0] * cell))
        if not placed:
            index = remaining[0]
            mask = masks[index]
            placed.append((index, 0.0, 0.0, 0.0, mask.shape[1] * cell,
                           mask.shape[0] * cell))
            remaining = remaining[1:]
        else:
            remaining = deferred
        pages.append(placed)
    return pages
