#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""NumPy versions of the few scipy.ndimage calls the sticker tools use.

Inkscape's own Python (for example the one inside the 1.5 AppImage) does not
ship scipy.  The tools use scipy when it can be imported and these plain
NumPy versions otherwise, so the extensions run on either installation.
"""

from __future__ import annotations

import math

import numpy as np

__all__ = [
    "label",
    "binary_fill_holes",
    "gaussian_filter",
    "square_dilate",
    "disk_dilate",
    "rotate",
]


def label(mask, connectivity=1):
    """Connected components: ``(labels, count)`` like scipy.ndimage.label.

    ``connectivity`` 1 joins neighbours along the axes (4-connected), 2 also
    joins diagonals (8-connected).  Implemented on row runs, so the work is
    proportional to the number of runs rather than to every join.
    """
    mask = np.asarray(mask, dtype=bool)
    height, width = mask.shape
    parent = []
    runs = []                 # (row, start, end) per run; index is the run id
    row_runs = []
    for y in range(height):
        row = mask[y]
        if not row.any():
            row_runs.append([])
            continue
        edges = np.flatnonzero(
            np.diff(np.concatenate(([False], row, [False])).astype(np.int8)))
        starts, ends = edges[0::2], edges[1::2]
        current = []
        for start, end in zip(starts, ends):
            rid = len(runs)
            runs.append((y, int(start), int(end)))
            parent.append(rid)
            for pstart, pend, pid in (row_runs[y - 1] if y else ()):
                if connectivity >= 2:
                    touches = start <= pend and pstart <= end
                else:
                    touches = start < pend and pstart < end
                if touches:
                    _union(parent, rid, pid)
            current.append((int(start), int(end), rid))
        row_runs.append(current)

    labels = np.zeros((height, width), dtype=np.int32)
    lookup = {}
    for rid, (y, start, end) in enumerate(runs):
        root = _find(parent, rid)
        number = lookup.get(root)
        if number is None:
            number = len(lookup) + 1
            lookup[root] = number
        labels[y, start:end] = number
    return labels, len(lookup)


def _find(parent, index):
    while parent[index] != index:
        parent[index] = parent[parent[index]]
        index = parent[index]
    return index


def _union(parent, a, b):
    root_a, root_b = _find(parent, a), _find(parent, b)
    if root_a != root_b:
        parent[root_b] = root_a


def _border_connected(mask):
    """The parts of ``mask`` that reach the image border (4-connected)."""
    mask = np.asarray(mask, dtype=bool)
    labels, count = label(mask, connectivity=1)
    if count == 0:
        return np.zeros(mask.shape, dtype=bool)
    edges = np.concatenate(
        [labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]])
    touching = np.unique(edges[edges > 0])
    if touching.size == 0:
        return np.zeros(mask.shape, dtype=bool)
    return np.isin(labels, touching)


def binary_fill_holes(mask):
    """Fill the holes enclosed by ``mask`` (as scipy's binary_fill_holes)."""
    mask = np.asarray(mask, dtype=bool)
    outside = _border_connected(~mask)
    return ~outside


def gaussian_filter(array, sigma):
    """Separable Gaussian blur of a 2-D array (as scipy's gaussian_filter)."""
    array = np.asarray(array, dtype=np.float64)
    sigma = float(sigma)
    if sigma <= 0 or array.ndim != 2:
        return array.copy()
    radius = int(4.0 * sigma + 0.5)      # scipy's default truncate = 4.0
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(x * x) / (2.0 * sigma * sigma))
    kernel /= kernel.sum()
    out = array
    for axis in (0, 1):
        pad = [(radius, radius) if i == axis else (0, 0)
               for i in range(out.ndim)]
        padded = np.pad(out, pad, mode="symmetric")
        windows = np.lib.stride_tricks.sliding_window_view(
            padded, 2 * radius + 1, axis=axis)
        out = np.tensordot(windows, kernel, axes=([-1], [0]))
    return out


def square_dilate(mask, cells):
    """Dilate by a square of radius ``cells`` (iterations of a 3x3 kernel)."""
    mask = np.asarray(mask, dtype=bool)
    cells = int(cells)
    if cells <= 0:
        return mask
    padded = np.pad(mask.astype(np.int32), cells)
    integral = np.zeros((padded.shape[0] + 1, padded.shape[1] + 1),
                        dtype=np.int32)
    np.cumsum(np.cumsum(padded, axis=0), axis=1, out=integral[1:, 1:])
    k = 2 * cells + 1
    sums = (integral[k:, k:] - integral[:-k, k:]
            - integral[k:, :-k] + integral[:-k, :-k])
    return sums > 0


def disk_dilate(mask, radius):
    """Dilate by a disk of ``radius`` pixels (Euclidean distance <= radius).

    Done by convolving with the disk, which needs no distance transform.  The
    result has the mask's shape; anything outside it is background.
    """
    mask = np.asarray(mask, dtype=bool)
    radius = float(radius)
    if radius <= 0:
        return mask
    height, width = mask.shape
    reach = int(math.ceil(radius))
    yy, xx = np.mgrid[-reach:reach + 1, -reach:reach + 1]
    kernel = ((yy * yy + xx * xx) <= radius * radius).astype(np.float32)
    kh, kw = kernel.shape
    shape = (height + kh - 1, width + kw - 1)
    source = np.zeros((height + 2 * reach, width + 2 * reach), dtype=np.float32)
    source[reach:reach + height, reach:reach + width] = mask
    spectrum = np.fft.rfft2(source, s=shape)
    kernel_spectrum = np.fft.rfft2(kernel, s=shape)
    conv = np.fft.irfft2(spectrum * kernel_spectrum, s=shape)
    out = conv[2 * reach:2 * reach + height,
               2 * reach:2 * reach + width] > 0.5
    return out


def rotate(mask, angle, reshape=True, order=0, mode="constant", cval=0):
    """Rotate a boolean mask by ``angle`` degrees, like scipy.ndimage.rotate.

    Only the calls the nesting makes are supported: a nearest-neighbour
    rotation of a 2-D mask, keeping the whole mask in the result.  The
    convention is scipy's (the same matrix and centre offsets).
    """
    mask = np.asarray(mask)
    angle = float(angle)
    height, width = mask.shape
    radians = math.radians(angle)
    c, s = math.cos(radians), math.sin(radians)
    if abs(c) < 1e-15:
        c = 0.0
    if abs(s) < 1e-15:
        s = 0.0
    if reshape:
        corners = np.array([[0, 0, height, height],
                            [0, width, 0, width]], dtype=np.float64)
        rotated = np.array([[c, s], [-s, c]]) @ corners
        spans = rotated.max(axis=1) - rotated.min(axis=1)
        out_height, out_width = (spans + 0.5).astype(int)
    else:
        out_height, out_width = height, width
    out_height, out_width = int(out_height), int(out_width)
    rot = np.array([[c, s], [-s, c]], dtype=np.float64)
    out_center = rot @ ((np.array([out_height, out_width]) - 1) / 2.0)
    in_center = (np.array([height, width], dtype=np.float64) - 1) / 2.0
    offset = in_center - out_center
    ys, xs = np.mgrid[0:out_height, 0:out_width].astype(np.float64)
    in_y = c * ys + s * xs + offset[0]
    in_x = -s * ys + c * xs + offset[1]
    valid = ((in_y >= 0) & (in_y <= height - 1)
             & (in_x >= 0) & (in_x <= width - 1))
    iy = np.floor(in_y + 0.5).astype(np.int64)
    ix = np.floor(in_x + 0.5).astype(np.int64)
    out = np.full((out_height, out_width), cval, dtype=mask.dtype)
    out[valid] = mask[iy[valid], ix[valid]]
    return out
