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
    """Trace the artwork once per offset in ``offsets_mm``.

    Returns ``(mode, clip, paths)``: how the artwork was found ("alpha" or
    "colour"), a path in the image element's own user space to clip the image
    with (only for opaque artwork, where the plain background was removed),
    and one document-space path per offset.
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

    element_matrix = sx.image_matrix(image, im.size)
    to_document = image.composed_transform()
    placement = sx.compose(to_document, element_matrix)
    scale_x = math.hypot(placement.a, placement.b)
    scale_y = math.hypot(placement.c, placement.d)
    scale = (scale_x + scale_y) / 2.0 or 1.0
    per_mm = sx.uu_per_mm(svg) / scale          # image pixels per millimetre

    if mode == "colour":
        # A photographed/JPEG background leaves pixel noise on the edge; even
        # it out over ~0.35 mm so the cut line stays clean.
        mask = core.smooth_mask(mask, min(4.0, max(0.5, 0.35 * per_mm)))
        if core.background_uniformity(im, tolerance) < 0.9:
            inkex.errormsg(
                "Warning: the image border is not one plain colour, so the "
                "background was probably not removed. Use artwork with a "
                "white or single-colour background, or raise the background "
                "tolerance."
            )
    mask = core.fill_internal_holes(mask)

    # Opaque artwork: also trace the bare silhouette so the background can be
    # clipped away from the printed picture itself.
    traced = ([0.0] + list(offsets_mm)) if mode == "colour" else list(offsets_mm)
    masks = core.offset_masks(mask, [offset * per_mm for offset in traced])

    element_paths = []
    for offset_mask, origin_x, origin_y in masks:
        if not offset_mask.any():
            element_paths.append(None)
            continue
        data, potrace_transform = core.trace_mask(offset_mask)
        path = Path(data)
        if potrace_transform:
            path = path.transform(Transform(potrace_transform))
        # mask pixels -> image pixels -> the image element's user space
        path = path.transform(
            sx.compose(element_matrix, Transform(translate=(origin_x, origin_y)))
        )
        element_paths.append(path)

    clip = element_paths.pop(0) if mode == "colour" else None
    paths = [
        None if path is None else path.transform(to_document)
        for path in element_paths
    ]
    return mode, clip, paths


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
            mode, clip, paths = trace_contours(
                image,
                self.svg,
                sx.document_path(self),
                self.options.threshold,
                self.options.tolerance,
                [offset for _, offset, _ in requests],
            )
            if clip is not None:
                # let the artwork print without its opaque background
                sx.clip_to_path(image, str(clip))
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
