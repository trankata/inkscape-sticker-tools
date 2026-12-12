#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Trace the alpha outline of the selected images into a ``Cut`` layer."""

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


def trace_image(image, svg, document_path, threshold=128, margin_mm=0.0):
    """Return a Path around ``image`` in document user units."""
    im = sx.load_image(image, document_path)
    mask = core.alpha_mask(im, threshold)
    if not mask.any():
        raise inkex.AbortExtension("An image is fully transparent; nothing to trace")
    mask = core.fill_internal_holes(mask)

    placement = sx.image_to_document(image, im.size)
    radius = 0.0
    if margin_mm > 0:
        # One image pixel in document units, averaged over both axes.
        scale_x = math.hypot(placement.a, placement.b)
        scale_y = math.hypot(placement.c, placement.d)
        scale = (scale_x + scale_y) / 2.0
        if scale > 0:
            radius = float(margin_mm) * sx.uu_per_mm(svg) / scale

    mask, origin_x, origin_y = core.dilate_mask(mask, radius)
    data, potrace_transform = core.trace_mask(mask)

    path = Path(data)
    if potrace_transform:
        path = path.transform(Transform(potrace_transform))
    # mask pixels -> image pixels -> document units
    path = path.transform(
        sx.compose(placement, Transform(translate=(origin_x, origin_y)))
    )
    return path


class StickerTrace(inkex.EffectExtension):
    def add_arguments(self, pars):
        pars.add_argument("--threshold", type=int, default=128)
        pars.add_argument("--margin", type=float, default=0.0)

    def effect(self):
        images = selected_images(self.svg)
        if not images:
            raise inkex.AbortExtension(
                "Select one or more transparent images (PNG/WebP) to trace"
            )
        layer = sx.cut_layer(self.svg)
        width = sx.uu_per_mm(self.svg) * 0.25
        for image in images:
            path = trace_image(
                image,
                self.svg,
                sx.document_path(self),
                threshold=self.options.threshold,
                margin_mm=self.options.margin,
            )
            element = PathElement()
            element.set("d", str(path))
            element.set("style", CUT_STYLE.format(color="#ff0000", width=width))
            layer.append(element)


if __name__ == "__main__":
    StickerTrace().run()
