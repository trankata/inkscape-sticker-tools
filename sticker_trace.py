#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Trace the alpha outline of the selected images.

Draws the cutting contour into a ``Cut`` layer and, optionally, printed
background offsets (bleed) directly under each image.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path as FilePath

import inkex
from inkex import Path, PathElement, Transform

HERE = FilePath(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sticker_core as core
import sticker_inkex as sx

CUT_COLOR = "#ff0000"
CUT_STYLE = (
    "fill:none;stroke:{color};stroke-width:{width:.4f};"
    "stroke-linejoin:round;stroke-linecap:round"
)


def selected_images(svg):
    """Images in the selection, including those inside selected groups."""
    images = []
    for element in svg.selection.values():
        if isinstance(element, inkex.Image):
            images.append(element)
        else:
            images.extend(
                node for node in element.iterdescendants()
                if isinstance(node, inkex.Image)
            )
    return images


def trace_contours(image, svg, document_path, threshold, tolerance, offsets_mm):
    """One path per offset in ``offsets_mm``, in document user units.

    Offset 0 follows the alpha edge exactly; larger values grow outwards.
    """
    im = sx.load_image(image, document_path)
    mode, mask = core.image_mask(im, threshold, tolerance)
    if not mask.any():
        if mode == "alpha":
            raise inkex.AbortExtension(
                "An image is fully transparent; nothing to trace"
            )
        raise inkex.AbortExtension(
            "No artwork found: the whole image looks like background"
        )
    if mode == "colour" and float(mask.mean()) > 0.999:
        inkex.errormsg(
            "Warning: the whole image looks like artwork, so the background "
            "was not recognised. Raise the background tolerance, or use a "
            "transparent PNG."
        )
    mask = core.fill_internal_holes(mask)

    placement = sx.image_to_document(image, im.size)
    scale_x = math.hypot(placement.a, placement.b)
    scale_y = math.hypot(placement.c, placement.d)
    scale = (scale_x + scale_y) / 2.0 or 1.0
    per_mm = sx.uu_per_mm(svg) / scale
    masks = core.offset_masks(mask, [offset * per_mm for offset in offsets_mm])

    paths = []
    for offset_mask, origin_x, origin_y in masks:
        if not offset_mask.any():
            paths.append(None)
            continue
        data, potrace_transform = core.trace_mask(offset_mask)
        path = Path(data)
        if potrace_transform:
            path = path.transform(Transform(potrace_transform))
        # mask pixels -> image pixels -> document units
        path = path.transform(
            sx.compose(placement, Transform(translate=(origin_x, origin_y)))
        )
        paths.append(path)
    return paths


def _style(color):
    return f"fill:{color};stroke:none"


class StickerTrace(inkex.EffectExtension):
    def add_arguments(self, pars):
        pars.add_argument("--threshold", type=int, default=128)
        pars.add_argument("--tolerance", type=int, default=16)
        pars.add_argument("--cut", type=inkex.Boolean, default=True)
        pars.add_argument("--cut_offset", type=float, default=1.0)
        pars.add_argument("--bg", type=inkex.Boolean, default=False)
        pars.add_argument("--bg_offset", type=float, default=4.0)
        pars.add_argument("--bg_color", type=inkex.Color,
                          default=inkex.Color(0xFFFFFFFF))

    def effect(self):
        images = selected_images(self.svg)
        if not images:
            raise inkex.AbortExtension(
                "Select one or more transparent images (PNG/WebP) to trace"
            )

        cut_enabled = bool(self.options.cut)
        cut_offset = max(0.0, float(self.options.cut_offset))

        printed = []
        if self.options.bg:
            printed.append((max(0.0, float(self.options.bg_offset)),
                            self.options.bg_color))
        if not cut_enabled and not printed:
            raise inkex.AbortExtension(
                "Nothing to draw: enable the cut contour or a printed background"
            )

        if cut_enabled and printed:
            outermost = max(offset for offset, _ in printed)
            if outermost < cut_offset:
                inkex.errormsg(
                    "Warning: the printed background is narrower than the cut "
                    "contour, so no printed border shows outside the cut line."
                )

        requests = [("print", offset, color) for offset, color in printed]
        if cut_enabled:
            requests.append(("cut", cut_offset, None))

        cut_layer = sx.cut_layer(self.svg) if cut_enabled else None
        cut_width = sx.uu_per_mm(self.svg) * 0.25

        for image in images:
            paths = trace_contours(
                image,
                self.svg,
                sx.document_path(self),
                self.options.threshold,
                self.options.tolerance,
                [offset for _, offset, _ in requests],
            )
            for (kind, _offset, color), path in zip(requests, paths):
                if path is None:
                    continue
                element = PathElement()
                element.set("d", str(path))
                if kind == "cut":
                    element.set(
                        "style", CUT_STYLE.format(color=CUT_COLOR, width=cut_width)
                    )
                    cut_layer.append(element)
                else:
                    element.set("style", _style(color))
                    # printed offset: directly under its artwork
                    image.addprevious(element)


if __name__ == "__main__":
    StickerTrace().run()
