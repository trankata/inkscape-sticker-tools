#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""One cutting contour around a whole composition (vectors, images, text)."""

from __future__ import annotations

import base64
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


def _rsvg_binary():
    for name in ("rsvg-convert", "rsvg-convert.exe"):
        found = shutil.which(name)
        if found:
            return found
    return None


_DRAWABLES = (ShapeElement, Image, Use, TextElement)


def _leaves(elements):
    """Every drawable inside the given elements, groups opened up, once each."""
    result = []
    seen = set()

    def walk(items):
        for element in items:
            marker = id(element)
            if marker in seen:
                continue
            seen.add(marker)
            if isinstance(element, (Layer, Group)):
                walk(list(element))
            elif isinstance(element, _DRAWABLES):
                result.append(element)

    walk(elements)
    return result


def _source_bbox(sources, document_path):
    """Union of the sources' boxes in user units, with a little padding."""
    boxes = []
    for element in sources:
        box = None
        if isinstance(element, Image):
            box = sx.image_visible_box(element, document_path)
        if box is None:
            box = sx.element_bbox(element, document_path)
        if box is not None and box[2] > box[0] and box[3] > box[1]:
            boxes.append(box)
    if not boxes:
        return None
    pad = 3.0
    return (min(b[0] for b in boxes) - pad, min(b[1] for b in boxes) - pad,
            max(b[2] for b in boxes) + pad, max(b[3] for b in boxes) + pad)


_MIMES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
          ".webp": "image/webp", ".gif": "image/gif"}


def _embed_images(root, document_path):
    """Inline linked pictures so the render copy needs no other files."""
    if not document_path:
        return
    base = FilePath(document_path).parent
    for element in root.iterdescendants():
        if not isinstance(element, Image):
            continue
        href = sx.image_href(element)
        if not href or href.startswith("data:"):
            continue
        target = FilePath(href)
        if href.startswith("file:"):
            target = FilePath(href[5:])
        elif not target.is_absolute():
            target = (base / href).resolve()
        if not target.is_file():
            continue
        mime = _MIMES.get(target.suffix.lower(), "image/png")
        payload = base64.b64encode(target.read_bytes()).decode("ascii")
        element.set(sx.XLINK_HREF, f"data:{mime};base64,{payload}")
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

    _embed_images(root, document_path)
    return root


def _render_picture(render_path, png_path, page, dpi, inkscape):
    """Render the page with Inkscape itself when possible, else rsvg-convert.

    Inkscape's own renderer keeps fonts and effects exactly as they are on
    screen, which matters when the composition contains text.  rsvg-convert is
    the fallback: it is fast and works while Inkscape runs, but it may pick a
    different font.
    """
    pixel_w = max(1, int(round(page[2] / 25.4 * dpi)))
    pixel_h = max(1, int(round(page[3] / 25.4 * dpi)))
    message = ""
    if inkscape:
        base = [inkscape, str(render_path), "--export-type=png",
                f"--export-filename={png_path}", "--export-area-page",
                f"--export-dpi={dpi}", "--export-background-opacity=0"]
        for extra in ([], [f"--app-id-tag=sticker-outline-{os.getpid()}"]):
            png_path.unlink(missing_ok=True)
            result = subprocess.run(base + extra, capture_output=True, text=True)
            if png_path.exists():
                return "inkscape"
            message = ((message + " " if message else "")
                       + (result.stderr or result.stdout or "").strip())
    rsvg = _rsvg_binary()
    if rsvg:
        png_path.unlink(missing_ok=True)
        result = subprocess.run(
            [rsvg, "-w", str(pixel_w), "-h", str(pixel_h),
             "-o", str(png_path), str(render_path)],
            capture_output=True, text=True)
        if png_path.exists():
            return "rsvg-convert"
        message = ((message + " " if message else "")
                   + (result.stderr or result.stdout or "").strip())
    return message[-400:]


class StickerOutline(inkex.EffectExtension):
    def _write_log(self, renderer, sources, box, crop, per_px, page):
        """Write what the last run measured, for support."""
        layers = []
        for element in sources:
            node = element.getparent()
            while node is not None:
                if isinstance(node, Layer):
                    layers.append((node.label or "?").strip())
                    break
                node = node.getparent()
        lines = [
            "Trace Composition - last run",
            f"renderer: {renderer if renderer in ('inkscape', 'rsvg-convert') else 'failed'}",
            f"sources: {len(sources)} drawables",
            f"text in selection: {self._has_text(sources)}",
            f"layers: {sorted(set(layers))}",
            f"box: {', '.join('%.2f' % value for value in box)}",
            f"page: {', '.join('%.2f' % value for value in page)}",
            f"crop px: {crop} | mm per px: {per_px:.5f}",
            "",
        ]
        for element in sources[:400]:
            try:
                element_box = sx.element_bbox(element, None)
            except Exception:
                element_box = None
            text = " | ".join(
                (t.text or "").strip() for t in element.xpath(".//svg:tspan")
            ) or (element.text or "").strip()
            lines.append(
                f"- {element.tag_name} id={element.get('id')!r} "
                f"bbox={tuple(round(v, 1) for v in element_box) if element_box else None}"
                + (f" text={text[:40]!r}" if text else ""))
        try:
            (HERE / "sticker_tools_outline_last_run.txt").write_text(
                "\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _has_text(self, sources):
        for element in sources:
            if isinstance(element, TextElement):
                return True
            if element.xpath(".//svg:text"):
                return True
        return False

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
        if inkscape is None and _rsvg_binary() is None:
            raise inkex.AbortExtension(
                "This command needs 'rsvg-convert' or Inkscape's command line "
                "program ('inkscape') on the PATH"
            )
        sources, in_mark = sheet_sources(self.svg)
        sources = _leaves(sources)          # a selected group means its parts
        if not sources:
            raise inkex.AbortExtension(
                "Select the whole composition (vectors, pictures, text) to "
                "outline"
            )

        if self._has_text(sources) and _rsvg_binary() and _inkscape_binary() is None:
            inkex.errormsg(
                "Warning: the composition contains text and is rendered by "
                "rsvg-convert, which may use another font."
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
        box = _source_bbox(sources, document_path)
        if box is None:
            raise inkex.AbortExtension("The selection has no visible size")
        render = _render_copy(self.svg, sources, document_path)
        page = sx.page_rect(self.svg, 0)
        temporary = FilePath(tempfile.mkdtemp(prefix="sticker-outline-"))
        render_path = temporary / "render.svg"
        render_path.write_bytes(inkex.etree.tostring(render))
        png_path = temporary / "render.png"
        try:
            renderer = _render_picture(render_path, png_path, page, dpi, inkscape)
            message = renderer
            if not png_path.exists():
                raise inkex.AbortExtension(
                    "Could not render the composition"
                    + (": " + message if message else
                       " (install rsvg-convert or check Inkscape)")
                )
            with PILImage.open(png_path) as image:
                full = np.asarray(image.convert("RGBA").getchannel("A")) > 8
        finally:
            if not os.environ.get("STICKER_OUTLINE_KEEP"):
                shutil.rmtree(temporary, ignore_errors=True)
            else:
                inkex.errormsg(f"debug: kept {temporary}")

        # crop the page render to the composition, keeping the page's scale
        per_px_x = page[2] / full.shape[1]
        per_px_y = page[3] / full.shape[0]
        left = int(max(0, np.floor((box[0] - page[0]) / per_px_x)))
        top = int(max(0, np.floor((box[1] - page[1]) / per_px_y)))
        right = int(min(full.shape[1], np.ceil((box[2] - page[0]) / per_px_x)))
        bottom = int(min(full.shape[0], np.ceil((box[3] - page[1]) / per_px_y)))
        if right <= left or bottom <= top:
            raise inkex.AbortExtension(
                "The composition is not on the first page"
            )
        mask = full[top:bottom, left:right]
        self._write_log(renderer, sources, box, (left, top, right, bottom),
                        per_px_x, page)
        size = (right - left, bottom - top)
        x0 = page[0] + left * per_px_x
        y0 = page[1] + top * per_px_y
        width = size[0] * per_px_x
        height = size[1] * per_px_y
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
