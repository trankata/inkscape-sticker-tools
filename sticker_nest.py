#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Nesting: place sticker silhouettes at any tilt, keeping a real gap.

Masks are boolean grids at a fixed cell size.  Placement is greedy: the
lowest-left free spot for each sticker over a set of candidate angles, checked
with a cross-correlation so it stays fast.
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage
from scipy.signal import fftconvolve


def rotate_mask(mask, angle_degrees):
    """Rotate a boolean mask, keeping all of it in the result."""
    angle = float(angle_degrees)
    if abs(angle) < 1e-9:
        return mask
    # scipy turns the array the other way round than SVG does on a y-down page
    rotated = ndimage.rotate(mask.astype(np.uint8), -angle, reshape=True,
                             order=0, mode="constant", cval=0)
    return rotated.astype(bool)


def _mark(occupied, mask, x, y, cells):
    """Mark a placed silhouette and everything within ``cells`` around it."""
    height, width = mask.shape
    if cells <= 0:
        occupied[y:y + height, x:x + width] |= mask
        return
    padded = np.pad(mask, cells)
    padded = ndimage.binary_dilation(padded, structure=np.ones((3, 3), dtype=bool),
                                     iterations=cells)
    top, left = y - cells, x - cells
    start_y, start_x = max(0, top), max(0, left)
    end_y, end_x = min(occupied.shape[0], y + height + cells), min(
        occupied.shape[1], x + width + cells)
    chunk = padded[start_y - top:end_y - top, start_x - left:end_x - left]
    occupied[start_y:end_y, start_x:end_x] |= chunk


def nest_pages(masks, cell, avail_w, avail_h, gap, angles):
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
    remaining = list(range(len(masks)))
    pages = []
    while remaining:
        occupied = np.zeros((rows, cols), dtype=bool)
        placed = []
        deferred = []
        for index in remaining:
            mask = masks[index]
            best = None
            for angle in angles:
                rotated = rotate_mask(mask, angle)
                ink = int(rotated.sum())
                if ink == 0:
                    continue
                if rotated.shape[0] > rows or rotated.shape[1] > cols:
                    continue
                if rotated.shape[0] > rows or rotated.shape[1] > cols:
                    continue
                # occupied holds the placed stickers *grown* by the gap, so the
                # bare silhouette here gives exactly one gap between two of them
                overlap = fftconvolve(occupied.astype(np.float32),
                                      rotated.astype(np.float32)[::-1, ::-1],
                                      mode="valid")
                free = overlap < 0.5
                if not free.any():
                    continue
                position = np.argwhere(free)[0]
                key = (int(position[0]), int(position[1]), float(angle))
                if best is None or key < best[0]:
                    best = (key, int(position[1]), int(position[0]), angle,
                            rotated)
            if best is None:
                deferred.append(index)
                continue
            _, x, y, angle, rotated = best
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
