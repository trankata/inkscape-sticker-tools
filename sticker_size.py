#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Give the selected stickers the same height (or width)."""

from __future__ import annotations

import sys
from pathlib import Path

import inkex
import numpy as np
from inkex import Image, PathElement, Transform

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sticker_core as core
import sticker_inkex as sx
from sticker_sheet import document_sources, sheet_sources, sticker_units


def _cut_box(elements):
    """Bounding box of the cutting contour, when the sticker has one."""
    for element in elements:
        if not isinstance(element, PathElement):
            continue
        node = element.getparent()
        while node is not None:
            if isinstance(node, inkex.Layer) and \
                    (node.label or "").strip().lower() == "cut":
                try:
                    box = element.bounding_box()
                except Exception:
                    return None
                if box is None:
                    return None
                return (box.left, box.top, box.right, box.bottom)
            node = node.getparent()
    return None


def _image_ink_box(image, document_path):
    """Where the artwork really is inside an image, background removed."""
    try:
        with sx.load_image(image, document_path) as im:
            mode, mask = core.image_mask(im, 128, 16)
            if mode == "colour":
                mask = core.smooth_mask(mask, 1.0)
            mask = core.fill_internal_holes(mask)
            if not mask.any():
                return None
            ys, xs = np.nonzero(mask)
            corners_px = ((xs.min(), ys.min()), (xs.max() + 1, ys.min()),
                          (xs.min(), ys.max() + 1), (xs.max() + 1, ys.max() + 1))
            matrix = sx.image_to_document(image, im.size)
            points = [matrix.apply_to_point(point) for point in corners_px]
            xs_doc = [point[0] for point in points]
            ys_doc = [point[1] for point in points]
            return (min(xs_doc), min(ys_doc), max(xs_doc), max(ys_doc))
    except Exception:
        return None


def _art_box(elements, document_path):
    boxes = []
    for element in elements:
        box = None
        if isinstance(element, Image):
            box = sx.image_visible_box(element, document_path)
            if box is None:
                box = _image_ink_box(element, document_path)
        if box is None:
            try:
                bb = element.bounding_box()
            except Exception:
                bb = None
            if bb is not None:
                box = (bb.left, bb.top, bb.right, bb.bottom)
        if box is not None and box[2] > box[0] and box[3] > box[1]:
            boxes.append(box)
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


class StickerSize(inkex.EffectExtension):
    def has_changed(self, ret):
        # inkex compares by serialising the whole document twice; this
        # extension always hands over its document, so skip that
        return True

    def add_arguments(self, pars):
        pars.add_argument("--pages", default="options")
        pars.add_argument("--mode", default="height")
        pars.add_argument("--target", type=float, default=60.0)
        pars.add_argument("--measure", default="auto")
        pars.add_argument("--align", default="none")
        pars.add_argument("--never_enlarge", type=inkex.Boolean, default=False)
        pars.add_argument("--all_objects", type=inkex.Boolean, default=False)

    def effect(self):
        if self.options.all_objects:
            sources, in_mark = document_sources(self.svg)
        else:
            sources, in_mark = sheet_sources(self.svg)
        if not sources:
            raise inkex.AbortExtension(
                "Select the stickers or pictures to make the same size"
            )
        document_path = sx.document_path(self)
        units, unmeasured = sticker_units(sources, document_path)
        if not units:
            raise inkex.AbortExtension("The selection has no visible size")

        target = max(0.1, float(self.options.target)) * sx.uu_per_mm(self.svg)
        mode = str(self.options.mode)
        measure_mode = str(self.options.measure)
        align = str(self.options.align)
        never_enlarge = bool(self.options.never_enlarge)

        scaled = []
        skipped = []
        rows = []
        for kind, (elements, _box) in enumerate(units):
            measure = None
            source = "cut line"
            if measure_mode in ("auto", "cut"):
                measure = _cut_box(elements)
            if measure is None:
                source = "artwork"
            if measure is None and measure_mode in ("auto", "artwork"):
                measure = _art_box(elements, document_path)
            if measure is None:
                skipped.append("no measurable size")
                continue
            width = measure[2] - measure[0]
            height = measure[3] - measure[1]
            current = height if mode == "height" else width
            if current <= 0:
                skipped.append("zero size")
                continue
            factor = target / current
            if never_enlarge and factor > 1.0 + 1e-9:
                skipped.append("would be enlarged")
                continue
            centre_x = (measure[0] + measure[2]) / 2.0
            anchor_y = measure[3] if align in ("bottom", "none") else (
                measure[1] if align == "top" else (measure[1] + measure[3]) / 2.0)
            matrix = sx.compose(
                Transform(translate=(centre_x, anchor_y)),
                sx.compose(
                    Transform(scale=(factor, factor)),
                    Transform(translate=(-centre_x, -anchor_y))))
            for element in elements:
                sx.apply_transform(element, matrix)
            scaled.append((elements, measure, factor))
            rows.append((kind, source, current, factor))

        if align != "none" and len(scaled) > 1:
            def anchor_of(measure, factor):
                centre_x = (measure[0] + measure[2]) / 2.0
                return centre_x, measure[3]

            reference = None
            for elements, measure, factor in scaled:
                centre_x, bottom = anchor_of(measure, factor)
                new_bottom = bottom + (factor - 1.0) * (bottom - measure[1])
                if reference is None:
                    reference = new_bottom
                dy = reference - new_bottom
                if abs(dy) > 1e-9:
                    for element in elements:
                        sx.translate(element, 0.0, dy)

        self._restore_cut_width()
        self._write_log(mode, target, rows)

        if skipped:
            inkex.errormsg(
                f"{len(scaled)} stickers resized, {len(skipped)} left alone: "
                + ", ".join(sorted(set(skipped))) + "."
            )

    def _write_log(self, mode, target, rows):
        """Record what was measured and scaled, for diagnosis."""
        mm = sx.uu_per_mm(self.svg)
        lines = ["Equal Size - last run",
                 f"mode: {mode}   target: {target / mm:.1f} mm", ""]
        for kind, source, current, factor in rows:
            lines.append(
                f"sticker {kind + 1}: measured by {source}: {current / mm:.2f} mm"
                f" -> x{factor:.3f} = {current * factor / mm:.2f} mm")
        if not rows:
            lines.append("nothing was measured")
        try:
            (HERE / "sticker_tools_size_last_run.txt").write_text(
                "\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _restore_cut_width(self):
        width = sx.uu_per_mm(self.svg) * 0.25
        for element in self.svg.iterdescendants():
            if not isinstance(element, PathElement):
                continue
            node = element.getparent()
            while node is not None:
                if isinstance(node, inkex.Layer) and \
                        (node.label or "").strip().lower() == "cut":
                    style = (element.get("style") or "")
                    parts = [part for part in style.split(";")
                             if part and not part.startswith("stroke-width")]
                    parts.append(f"stroke-width:{width:.4f}")
                    element.set("style", ";".join(parts))
                    break
                node = node.getparent()


if __name__ == "__main__":
    StickerSize().run()
