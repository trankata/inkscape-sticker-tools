#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Repeat the selected stickers as a grid on the current page.

Every sticker in the selection (its artwork, printed background and cut
contour) is detected by bounding-box overlap, and each kind gets the
requested number of copies.
"""

from __future__ import annotations

import sys
from pathlib import Path

import inkex
from inkex import Layer

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sticker_core as core
import sticker_inkex as sx


def _inside_mark_layer(element, mark):
    node = element.getparent()
    while node is not None:
        if node is mark:
            return True
        node = node.getparent()
    return False


def sheet_sources(svg):
    """Selection flattened to drawable objects, without the Mark layer."""
    mark = sx.find_layer(svg, "Mark")
    sources = []
    for element in svg.selection.values():
        if isinstance(element, Layer):
            sources.extend(list(element))
        else:
            sources.append(element)
    if mark is not None:
        sources = [el for el in sources if not _inside_mark_layer(el, mark)]
    return sources


def _union(boxes):
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def sticker_units(sources, document_path):
    """Group the selection into stickers by overlapping bounding boxes.

    Returns ``[(elements, (left, top, right, bottom)), ...]`` ordered left to
    right, top to bottom.
    """
    boxes = [sx.element_bbox(el, document_path) for el in sources]
    known = [(box, element) for box, element in zip(boxes, sources) if box]
    if not known:
        return []
    groups = core.cluster_boxes([box for box, _ in known])
    units = []
    for indices in groups:
        elements = [known[index][1] for index in indices]
        box = _union([known[index][0] for index in indices])
        units.append((elements, box))
    units.sort(key=lambda unit: (round(unit[1][1], 6), round(unit[1][0], 6)))
    return units


class StickerSheet(inkex.EffectExtension):
    def add_arguments(self, pars):
        pars.add_argument("--copies", type=int, default=20)
        pars.add_argument("--columns", type=int, default=0)
        pars.add_argument("--gap_x", type=float, default=3.0)
        pars.add_argument("--gap_y", type=float, default=3.0)
        pars.add_argument("--margin", type=float, default=8.0)

    def effect(self):
        sources = sheet_sources(self.svg)
        if not sources:
            raise inkex.AbortExtension(
                "Select the stickers to repeat: the artwork together with its "
                "red Cut contour and printed background (a rubber-band "
                "selection around them does that)"
            )

        document_path = sx.document_path(self)
        units = sticker_units(sources, document_path)
        if not units:
            raise inkex.AbortExtension("The selection has no visible size")

        kinds = len(units)
        copies = max(1, int(self.options.copies))
        total = kinds * copies
        cell_w = max(box[2] - box[0] for _, box in units)
        cell_h = max(box[3] - box[1] for _, box in units)
        if cell_w <= 0 or cell_h <= 0:
            raise inkex.AbortExtension("The selection has no visible size")

        page_x, page_y, page_w, page_h = sx.get_page_rect(self.svg)
        mm = sx.uu_per_mm(self.svg)
        margin = max(0.0, float(self.options.margin)) * mm
        area_x = page_x + margin
        area_y = page_y + margin
        area_w = page_w - 2 * margin
        area_h = page_h - 2 * margin
        gap_x = max(0.0, float(self.options.gap_x)) * mm
        gap_y = max(0.0, float(self.options.gap_y)) * mm

        def layout(columns):
            return core.grid_layout(total, cell_w, cell_h, area_w, area_h,
                                    gap_x=gap_x, gap_y=gap_y, columns=columns)

        columns = int(self.options.columns)
        try:
            if columns > 0:
                positions, _, _ = layout(columns)
            else:
                # one row per kind looks best; fall back to fitting as many
                # columns as possible when the kinds do not fit side by side
                try:
                    positions, _, _ = layout(kinds if kinds > 1 else 0)
                except ValueError:
                    positions, _, _ = layout(0)
        except ValueError as exc:
            raise inkex.AbortExtension(str(exc))

        for kind, (elements, box) in enumerate(units):
            left, top, right, bottom = box
            cells = list(range(kind, total, kinds))
            first = cells[0]
            dx = area_x + positions[first][0] + (cell_w - (right - left)) / 2.0 - left
            dy = area_y + positions[first][1] + (cell_h - (bottom - top)) / 2.0 - top
            for element in elements:
                sx.translate(element, dx, dy)
            for cell in cells[1:]:
                step_x = positions[cell][0] - positions[first][0]
                step_y = positions[cell][1] - positions[first][1]
                for element in elements:
                    duplicate = element.duplicate()
                    sx.translate(duplicate, step_x, step_y)


if __name__ == "__main__":
    StickerSheet().run()
