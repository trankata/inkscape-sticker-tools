#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Trace the outline of the selected images.

Draws the cutting contour into a ``Cut`` layer and, optionally, a printed
background under the artwork.  A single image holding several separate
pictures can be split into independent stickers.
"""

from __future__ import annotations

import base64
import io
import math
import sys
from pathlib import Path as FilePath

import inkex
import numpy as np
from inkex import Path, PathElement, Transform
from PIL import Image

HERE = FilePath(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sticker_core as core
import sticker_inkex as sx

CUT_COLOR = "#ff0000"
STICKER_ATTR = "data-sticker"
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


def _context(image, svg, document_path, threshold, tolerance, shadow=0.0):
    """Load one image and work out its ink mask and placement."""
    im = sx.load_image(image, document_path)
    mode, mask = core.image_mask(im, threshold, tolerance, shadow)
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
        # JPEG noise along the edge: even it out over ~0.35 mm.
        mask = core.smooth_mask(mask, min(4.0, max(0.5, 0.35 * per_mm)))
        if not shadow and core.background_uniformity(im, tolerance) < 0.9:
            inkex.errormsg(
                "Warning: the image border is not one plain colour, so the "
                "background was probably not removed. Use artwork with a "
                "white or single-colour background, or raise the background "
                "tolerance."
            )
    mask = core.fill_internal_holes(mask)
    return {
        "im": im,
        "mode": mode,
        "mask": mask,
        "element_matrix": element_matrix,
        "to_document": to_document,
        "placement": placement,
        "per_mm": per_mm,
    }


def _trace_one(ctx, mask, offset_mm):
    """Trace one mask at one offset, in the image element's user space."""
    grown, origin_x, origin_y = core.offset_masks(mask, [offset_mm * ctx["per_mm"]])[0]
    if not grown.any():
        return None
    data, potrace_transform = core.trace_mask(grown)
    path = Path(data)
    if potrace_transform:
        path = path.transform(Transform(potrace_transform))
    # mask pixels -> image pixels -> the image element's user space
    return path.transform(
        sx.compose(ctx["element_matrix"], Transform(translate=(origin_x, origin_y)))
    )


def trace_contours(image, svg, document_path, threshold, tolerance, offsets_mm,
                   shadow=0.0):
    """One document-space path per offset, plus a clip path for opaque art.

    Returns ``(mode, clip, paths)``.
    """
    ctx = _context(image, svg, document_path, threshold, tolerance, shadow)
    clip = _trace_one(ctx, ctx["mask"], 0.0) if ctx["mode"] == "colour" else None
    paths = [_trace_one(ctx, ctx["mask"], offset) for offset in offsets_mm]
    return (
        ctx["mode"],
        clip,
        [None if path is None else path.transform(ctx["to_document"])
         for path in paths],
    )


def _crop_art(im, island, box):
    """Cut one sticker out of the artwork, with everything else transparent."""
    x0, y0, x1, y1 = box
    crop = im.crop((x0, y0, x1, y1)).convert("RGBA")
    piece = island[y0:y1, x0:x1]
    alpha = np.asarray(crop.getchannel("A"), dtype=np.float32)
    soft = core.ndimage.gaussian_filter(piece.astype(np.float32), 0.7)
    alpha = np.clip(alpha * np.clip(soft, 0.0, 1.0), 0, 255).astype(np.uint8)
    pixels = np.dstack([
        np.asarray(crop)[..., :3].astype(np.uint8),
        alpha,
    ])
    return Image.fromarray(pixels, "RGBA")


def split_stickers(image, svg, document_path, threshold, tolerance, offsets_mm,
                   shadow=0.0, min_area_ratio=0.0005):
    """Split one image into independent stickers.

    Returns ``[{"crop", "matrix", "paths", "box"}, ...]``: the artwork of every
    sticker as its own image, the transform that puts it in the document, and
    one document-space path per offset.
    """
    ctx = _context(image, svg, document_path, threshold, tolerance, shadow)
    mask = ctx["mask"]
    min_area = max(16, int(round(mask.size * min_area_ratio)))
    pieces = []
    for island in core.label_islands(mask, min_area):
        island = core.fill_internal_holes(island)
        ys, xs = np.nonzero(island)
        box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
        paths = [_trace_one(ctx, island, offset) for offset in offsets_mm]
        pieces.append({
            "crop": _crop_art(ctx["im"], island, box),
            "matrix": sx.compose(ctx["placement"],
                                 Transform(translate=(box[0], box[1]))),
            "paths": [None if path is None else path.transform(ctx["to_document"])
                      for path in paths],
            "box": box,
        })
    return pieces


def _piece_image(piece):
    buffer = io.BytesIO()
    piece["crop"].save(buffer, format="PNG")
    payload = base64.b64encode(buffer.getvalue()).decode("ascii")
    width, height = piece["crop"].size
    element = inkex.Image()
    element.set("x", "0")
    element.set("y", "0")
    element.set("width", f"{width}")
    element.set("height", f"{height}")
    element.set("preserveAspectRatio", "none")
    element.set(sx.XLINK_HREF, "data:image/png;base64," + payload)
    return element


def _style(color):
    return f"fill:{color};stroke:none"


class StickerTrace(inkex.EffectExtension):
    def add_arguments(self, pars):
        pars.add_argument("--threshold", type=int, default=128)
        pars.add_argument("--tolerance", type=int, default=16)
        pars.add_argument("--shadow", type=int, default=0)
        pars.add_argument("--separate", type=inkex.Boolean, default=False)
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
                "Select one or more images (PNG/WebP/JPG) to trace"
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
        if cut_enabled and printed and printed[0][0] < cut_offset:
            inkex.errormsg(
                "Warning: the printed background is narrower than the cut "
                "contour, so no printed border shows outside the cut line."
            )

        requests = [("print", offset, color) for offset, color in printed]
        if cut_enabled:
            requests.append(("cut", cut_offset, None))
        offsets = [offset for _, offset, _ in requests]

        cut_layer = sx.cut_layer(self.svg) if cut_enabled else None
        cut_width = sx.uu_per_mm(self.svg) * 0.25
        document_path = sx.document_path(self)

        for image in images:
            if self.options.separate:
                self._place_pieces(image, document_path, offsets, requests,
                                   cut_layer, cut_width)
                continue
            marker = self.svg.get_unique_id("sticker")
            image.set(STICKER_ATTR, marker)
            mode, clip, paths = trace_contours(
                image, self.svg, document_path,
                self.options.threshold, self.options.tolerance, offsets,
                shadow=self.options.shadow)
            if clip is not None:
                sx.clip_to_path(image, str(clip))
            for (kind, _offset, color), path in zip(requests, paths):
                if path is None:
                    continue
                element = PathElement()
                element.set("d", str(path))
                element.set(STICKER_ATTR, marker)
                if kind == "cut":
                    element.set(
                        "style", CUT_STYLE.format(color=CUT_COLOR, width=cut_width)
                    )
                    cut_layer.append(element)
                else:
                    element.set("style", _style(color))
                    image.addprevious(element)

    def _place_pieces(self, image, document_path, offsets, requests, cut_layer,
                      cut_width):
        pieces = split_stickers(
            image, self.svg, document_path,
            self.options.threshold, self.options.tolerance, offsets,
            shadow=self.options.shadow)
        if not pieces:
            raise inkex.AbortExtension("No artwork to split into stickers")
        parent = image.getparent()
        try:
            inverse = sx.invert(parent.composed_transform())
        except ValueError:
            inverse = Transform()

        for piece in pieces:
            marker = self.svg.get_unique_id("sticker")
            for (kind, _offset, color), path in zip(requests, piece["paths"]):
                if path is None:
                    continue
                element = PathElement()
                element.set("d", str(path))
                element.set(STICKER_ATTR, marker)
                if kind == "cut":
                    element.set(
                        "style", CUT_STYLE.format(color=CUT_COLOR, width=cut_width)
                    )
                    cut_layer.append(element)
                else:
                    element.set("style", _style(color))
                    image.addprevious(element)
            art = _piece_image(piece)
            art.set(STICKER_ATTR, marker)
            art.transform = sx.compose(inverse, piece["matrix"])
            image.addprevious(art)
        parent.remove(image)


if __name__ == "__main__":
    StickerTrace().run()
