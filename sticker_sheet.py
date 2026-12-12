#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Repeat the selected stickers as a grid on a page.

Every sticker in the selection (its artwork, printed background and cut
contour) is detected by bounding-box overlap, so several kinds can go on the
same page and only what you select is placed.  Copies that do not fit spill
over to the following pages, and one cut-ready SVG is written per page so the
SkyCut extension can cut one sheet at a time.
"""

from __future__ import annotations

import math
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
        pars.add_argument("--page", type=int, default=1)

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

        columns = int(self.options.columns)
        wanted = columns if columns > 0 else (kinds if kinds > 1 else 0)
        cols, rows, per_page = core.grid_capacity(
            cell_w, cell_h, area_w, area_h, gap_x, gap_y, wanted)
        if per_page <= 0 and wanted:
            cols, rows, per_page = core.grid_capacity(
                cell_w, cell_h, area_w, area_h, gap_x, gap_y, 0)
        if per_page <= 0:
            raise inkex.AbortExtension(
                "The sticker does not fit on the page area. Reduce the page "
                "margin or use a larger page."
            )

        pages = int(math.ceil(total / per_page))
        # A single sheet is centred by the rows it really uses; when the
        # copies continue on further pages, every page uses the full grid so
        # the stickers line up from page to page.
        try:
            positions, _, _ = core.grid_layout(
                total if pages == 1 else per_page,
                cell_w, cell_h, area_w, area_h,
                gap_x=gap_x, gap_y=gap_y, columns=cols)
        except ValueError as exc:
            raise inkex.AbortExtension(str(exc))
        positions = positions[:per_page] if pages > 1 else positions
        start_page = max(1, int(self.options.page))
        first_index = start_page - 1
        last_index = first_index + pages - 1
        existing = len(self.svg.namedview.get_pages())
        if last_index >= existing:
            if not hasattr(self.svg.namedview, "new_page"):
                raise inkex.AbortExtension(
                    "Several pages need Inkscape 1.2 or newer"
                )
            for index in range(existing, last_index + 1):
                self.svg.namedview.new_page(
                    f"{page_x:g}", f"{page_y + index * page_h:g}",
                    f"{page_w:g}", f"{page_h:g}")

        # Absolute top-left corner of every cell, page by page.
        cell_origins = []
        for cell in range(total):
            page_offset, slot = divmod(cell, per_page)
            px, py = positions[slot]
            cell_origins.append((
                area_x + px,
                area_y + py + (first_index + page_offset) * page_h,
            ))

        for kind, (elements, box) in enumerate(units):
            left, top, right, bottom = box
            cells = list(range(kind, total, kinds))
            first = cells[0]
            first_x, first_y = cell_origins[first]
            dx = first_x + (cell_w - (right - left)) / 2.0 - left
            dy = first_y + (cell_h - (bottom - top)) / 2.0 - top
            for element in elements:
                sx.translate(element, dx, dy)
            for cell in cells[1:]:
                target_x, target_y = cell_origins[cell]
                step_x = target_x - first_x
                step_y = target_y - first_y
                for element in elements:
                    duplicate = element.duplicate()
                    sx.translate(duplicate, step_x, step_y)

        self._write_sheet_files(document_path, total)

    def _write_sheet_files(self, document_path, total):
        pages = self.svg.namedview.get_pages()
        if len(pages) < 2:
            return
        rects = []
        for index in range(len(pages)):
            try:
                bb = self.svg.get_page_bbox(index)
                rects.append((bb.left, bb.top, bb.width, bb.height))
            except Exception:
                page = pages[index]
                rects.append((
                    float(page.get("x", 0) or 0), float(page.get("y", 0) or 0),
                    float(page.get("width", 0) or 0),
                    float(page.get("height", 0) or 0),
                ))
        if not document_path:
            inkex.errormsg(
                f"{total} stickers on {len(rects)} pages. Save the document "
                "first to also get one cut-ready SVG per page."
            )
            return
        try:
            written = sx.write_sheet_files(self.svg, document_path, rects)
        except OSError as exc:
            inkex.errormsg(f"Could not write the per-page files: {exc}")
            return
        names = ", ".join(path.name for path in written)
        inkex.errormsg(
            f"{total} stickers on {len(rects)} pages. "
            f"Cut-ready files: {names}"
        )


if __name__ == "__main__":
    StickerSheet().run()
