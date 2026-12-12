#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Repeat the selected sticker artwork as a grid on the current page."""

from __future__ import annotations

import sys
from pathlib import Path

import inkex
from inkex import PathElement, Style
from inkex import Layer

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sticker_core as core
import sticker_inkex as sx

MARKER_ATTR = "data-type"
MARKER_VALUE = "sheet-mark"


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


def union_boxes(boxes):
    left = min(box[0] for box in boxes)
    top = min(box[1] for box in boxes)
    right = max(box[2] for box in boxes)
    bottom = max(box[3] for box in boxes)
    return left, top, right, bottom


class StickerSheet(inkex.EffectExtension):
    def add_arguments(self, pars):
        pars.add_argument("--copies", type=int, default=20)
        pars.add_argument("--columns", type=int, default=0)
        pars.add_argument("--gap_x", type=float, default=3.0)
        pars.add_argument("--gap_y", type=float, default=3.0)
        pars.add_argument("--margin", type=float, default=8.0)
        pars.add_argument("--markers", type=inkex.Boolean, default=False)

    def effect(self):
        sources = sheet_sources(self.svg)
        if not sources:
            raise inkex.AbortExtension(
                "Select the sticker artwork to repeat: the image together with "
                "its red Cut contour (or a group holding both)"
            )

        boxes = [
            box for box in (sx.element_bbox(el, sx.document_path(self)) for el in sources)
            if box is not None
        ]
        if not boxes:
            raise inkex.AbortExtension("The selection has no visible size")
        left, top, right, bottom = union_boxes(boxes)
        sticker_w, sticker_h = right - left, bottom - top
        if sticker_w <= 0 or sticker_h <= 0:
            raise inkex.AbortExtension("The selection has no visible size")

        page_x, page_y, page_w, page_h = sx.get_page_rect(self.svg)
        mm = sx.uu_per_mm(self.svg)
        margin = max(0.0, float(self.options.margin)) * mm
        area_w = page_w - 2 * margin
        area_h = page_h - 2 * margin

        try:
            positions, columns, rows = core.grid_layout(
                self.options.copies,
                sticker_w,
                sticker_h,
                area_w,
                area_h,
                gap_x=max(0.0, self.options.gap_x) * mm,
                gap_y=max(0.0, self.options.gap_y) * mm,
                columns=self.options.columns,
            )
        except ValueError as exc:
            raise inkex.AbortExtension(str(exc))

        area_x = page_x + margin
        area_y = page_y + margin
        base_x, base_y = positions[0]
        dx0 = area_x + base_x - left
        dy0 = area_y + base_y - top
        for element in sources:
            sx.translate(element, dx0, dy0)

        for px, py in positions[1:]:
            dx, dy = px - base_x, py - base_y
            for element in sources:
                duplicate = element.duplicate()
                sx.translate(duplicate, dx, dy)

        if self.options.markers:
            self._add_markers(area_x, area_y, area_w, area_h, margin)

    def _add_markers(self, area_x, area_y, area_w, area_h, margin):
        if margin <= 0:
            raise inkex.AbortExtension(
                "Registration marks need a page margin; set one of at least 2 mm"
            )
        mm = sx.uu_per_mm(self.svg)
        arm = min(margin, 15.0 * mm)
        stroke = 0.3 * mm
        layer = sx.mark_layer(self.svg)
        for old in layer.xpath(f".//svg:path[@{MARKER_ATTR}='{MARKER_VALUE}']"):
            old.getparent().remove(old)

        x0, y0 = area_x, area_y
        x1, y1 = area_x + area_w, area_y + area_h
        corners = [
            ((x0 - arm, y0), (x0, y0), (x0, y0 - arm)),
            ((x1 + arm, y0), (x1, y0), (x1, y0 - arm)),
            ((x1 + arm, y1), (x1, y1), (x1, y1 + arm)),
            ((x0 - arm, y1), (x0, y1), (x0, y1 + arm)),
        ]
        style = Style({
            "stroke": "#000000",
            "stroke-width": stroke,
            "fill": "none",
            "stroke-linecap": "square",
        })
        for start, corner, end in corners:
            element = PathElement()
            element.set(
                "d",
                f"M {start[0]:.4f},{start[1]:.4f} "
                f"L {corner[0]:.4f},{corner[1]:.4f} "
                f"L {end[0]:.4f},{end[1]:.4f}",
            )
            element.set(MARKER_ATTR, MARKER_VALUE)
            element.style = style
            layer.append(element)
        layer.set("sodipodi:insensitive", "true")


if __name__ == "__main__":
    StickerSheet().run()
