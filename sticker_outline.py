#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""One cutting contour around a whole composition (vectors, images, text)."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path as FilePath

import inkex
import numpy as np
from inkex import (Group, Image, Layer, Path as SvgPath, PathElement,
                   ShapeElement, TextElement, Transform, Use)
from PIL import Image as PILImage

HERE = FilePath(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sticker_core as core
import sticker_inkex as sx
from sticker_sheet import sheet_sources

STICKER_ATTR = "data-sticker"
CUT_COLOR = "#ff0000"
PX96_PER_MM = 96.0 / 25.4


def _inkscape_binary():
    for name in ("inkscape", "inkscape.exe"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _absolute_image_paths(root, document_path):
    """Point relative picture links at real files so a copy still renders."""
    if not document_path:
        return
    base = FilePath(document_path).parent
    for element in root.iterdescendants():
        if not isinstance(element, Image):
            continue
        href = sx.image_href(element)
        if not href or href.startswith(("data:", "file:", "/", "http:", "https:")):
            continue
        target = (base / href).resolve()
        if target.exists():
            element.set(sx.XLINK_HREF, target.as_uri())
            element.attrib.pop(sx.SODIPODI_ABSREF, None)


def _render_copy(svg, sources, document_path):
    """A copy of the document showing only the sources, unchanged otherwise.

    Nothing is moved or re-grouped: moving elements would break clip paths and
    masks that point at them, so the rest is simply hidden instead.
    """
    data = inkex.etree.tostring(svg)
    root = inkex.load_svg(io.BytesIO(data)).getroot()
    selected = {element.get("id") for element in sources if element.get("id")}

    for element in root.iterdescendants():
        if isinstance(element, (Group, Layer)):
            continue
        if not isinstance(element, (ShapeElement, Image, Use, TextElement)):
            continue
        if sx.is_definition(element):
            continue
        if element.get("id") in selected:
            element.attrib.pop("filter", None)
            style = element.get("style")
            if style and "filter:" in style:
                element.set("style", ";".join(
                    part for part in style.split(";")
                    if part and not part.strip().startswith("filter")))
        else:
            style = element.get("style") or ""
            element.set("style", style.rstrip(";") + ";display:none")

    _absolute_image_paths(root, document_path)
    return root


def _query_drawing_bbox(inkscape, path):
    """The drawing box of the document (which holds only the sources)."""
    result = subprocess.run([inkscape, str(path), "--query-all"],
                            capture_output=True, text=True, check=True)
    for line in result.stdout.splitlines():
        parts = line.strip().split(",")
        if len(parts) == 5:
            try:
                x, y, width, height = (float(value) for value in parts[1:])
            except ValueError:
                continue
            return (x / PX96_PER_MM, y / PX96_PER_MM,
                    width / PX96_PER_MM, height / PX96_PER_MM)
    raise inkex.AbortExtension(
        "Inkscape could not measure the composition; nothing to outline"
    )


class StickerOutline(inkex.EffectExtension):
    def add_arguments(self, pars):
        pars.add_argument("--cut", type=inkex.Boolean, default=True)
        pars.add_argument("--cut_offset", type=float, default=1.0)
        pars.add_argument("--bg", type=inkex.Boolean, default=False)
        pars.add_argument("--bg_offset", type=float, default=4.0)
        pars.add_argument("--bg_color", type=inkex.Color,
                          default=inkex.Color(0xFFFFFFFF))
        pars.add_argument("--dpi", type=int, default=600)
        pars.add_argument("--smooth", type=float, default=0.35)
        pars.add_argument("--fill_holes", type=inkex.Boolean, default=False)

    def effect(self):
        inkscape = _inkscape_binary()
        if inkscape is None:
            raise inkex.AbortExtension(
                "This command needs Inkscape's command line program "
                "('inkscape') on the PATH"
            )
        sources, in_mark = sheet_sources(self.svg)
        if not sources:
            raise inkex.AbortExtension(
                "Select the whole composition (vectors, pictures, text) to "
                "outline"
            )

        cut_enabled = bool(self.options.cut)
        printed = []
        if self.options.bg:
            printed.append((max(0.0, float(self.options.bg_offset)),
                            self.options.bg_color))
        if not cut_enabled and not printed:
            raise inkex.AbortExtension(
                "Nothing to draw: enable the cut contour or a printed background"
            )
        dpi = max(150, min(2400, int(self.options.dpi)))
        smooth_mm = max(0.0, float(self.options.smooth))
        cut_offset = max(0.0, float(self.options.cut_offset))

        document_path = sx.document_path(self)
        render = _render_copy(self.svg, sources, document_path)
        temporary = FilePath(tempfile.mkdtemp(prefix="sticker-outline-"))
        render_path = temporary / "render.svg"
        render_path.write_bytes(inkex.etree.tostring(render))
        png_path = temporary / "render.png"
        try:
            x0, y0, width, height = _query_drawing_bbox(inkscape, render_path)
            command = [
                inkscape, str(render_path), "--export-type=png",
                f"--export-filename={png_path}", "--export-area-drawing",
                f"--export-dpi={dpi}", "--export-background-opacity=0",
            ]
            # while this extension runs inside Inkscape, a plain second call can
            # be handed to the running window and return without doing anything
            env = {key: value for key, value in os.environ.items()
                   if not key.startswith(("INKSCAPE_", "SELF_"))}
            attempt = subprocess.run(
                command + [f"--app-id-tag=sticker-outline-{os.getpid()}"],
                capture_output=True, text=True, env=env)
            if not png_path.exists():
                attempt = subprocess.run(command, capture_output=True, text=True,
                                         env=env)
            if not png_path.exists():
                message = (attempt.stderr or attempt.stdout or "").strip()
                raise inkex.AbortExtension(
                    "Inkscape could not render the composition"
                    + (": " + message[-400:] if message else "")
                )
            with PILImage.open(png_path) as image:
                alpha = image.convert("RGBA").getchannel("A")
                mask = np.asarray(alpha) > 8
                size = image.size
        finally:
            shutil.rmtree(temporary, ignore_errors=True)
        if not mask.any():
            raise inkex.AbortExtension("The composition is empty; nothing to trace")

        scale_x = width / size[0]
        scale_y = height / size[1]
        scale = (scale_x + scale_y) / 2.0
        if smooth_mm and scale > 0:
            mask = core.smooth_mask(mask, smooth_mm / scale)
        if self.options.fill_holes:
            mask = core.fill_internal_holes(mask)
        if mask.mean() > 0.9:
            inkex.errormsg(
                "Warning: the composition fills its whole box, so the outline "
                "follows that box. Pictures with a painted background join the "
                "outline — trace them separately or cut the background first."
            )

        if os.environ.get("STICKER_OUTLINE_DEBUG"):
            ys, xs = np.nonzero(mask)
            inkex.errormsg(
                f"debug: bbox={x0:.2f},{y0:.2f} {width:.2f}x{height:.2f} "
                f"png={size} scale={scale_x:.6f},{scale_y:.6f} "
                f"mask_bbox_px={xs.min()},{ys.min()},{xs.max()},{ys.max()}"
            )

        def contour(offset_mm):
            grown, origin_x, origin_y = core.offset_masks(
                mask, [offset_mm / scale])[0] if scale > 0 else (mask, 0, 0)
            data, potrace_transform = core.trace_mask(grown)
            path = SvgPath(data)
            if potrace_transform:
                path = path.transform(Transform(potrace_transform))
            path = path.transform(Transform(translate=(origin_x, origin_y)))
            path = path.transform(Transform(scale=(scale_x, scale_y)))
            return path.transform(Transform(translate=(x0, y0)))

        marker = self.svg.get_unique_id("sticker")
        cut_layer = sx.cut_layer(self.svg) if cut_enabled else None
        cut_width = sx.uu_per_mm(self.svg) * 0.25
        for element in sources:
            element.set(STICKER_ATTR, marker)

        first = min((element for element in sources), key=lambda el: (
            el.getparent().index(el) if el.getparent() is not None else 0))
        parent = first.getparent()
        if parent is None:
            parent = self.svg
        position = parent.index(first)

        for offset, color in printed:
            background = PathElement()
            background.set("d", str(contour(offset)))
            background.set("style", f"fill:{color};stroke:none")
            background.set(STICKER_ATTR, marker)
            parent.insert(position, background)
            position += 1

        if cut_enabled:
            element = PathElement()
            element.set("d", str(contour(cut_offset)))
            element.set("style",
                        f"fill:none;stroke:{CUT_COLOR};stroke-width:{cut_width}"
                        ";stroke-linejoin:round")
            element.set(STICKER_ATTR, marker)
            cut_layer.append(element)

        if in_mark:
            inkex.errormsg(
                f"{len(in_mark)} objects in the Mark layer were left out of the "
                "outline."
            )


if __name__ == "__main__":
    StickerOutline().run()
