#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Trace the outline of the selected images.

Draws the cutting contour into a ``Cut`` layer and, optionally, a printed
background under the artwork.  A single image holding several separate
pictures can be split into independent stickers.
"""

from __future__ import annotations

import base64
import copy
import io
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path as FilePath

import inkex
import numpy as np
from inkex import ClipPath, Path, PathElement, Transform
from PIL import Image

HERE = FilePath(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sticker_core as core
import sticker_inkex as sx

CUT_COLOR = "#ff0000"
CUT_GREEN = "#00ff00"          # SkyCut reads green as its own tool
STICKER_ATTR = "data-sticker"
MADE_ATTR = "data-sticker-made"
FULL_CUT_INSET = 0.5        # mm: the red full cut sits inside the background
                            # edge, so no white paper shows at the border
CUT_STYLE = (
    "fill:none;stroke:{color};stroke-width:{width:.4f};"
    "stroke-linejoin:round;stroke-linecap:round;filter:none"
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


_DRAWABLES = (inkex.ShapeElement, inkex.Image, inkex.Use, inkex.TextElement)
_MIMES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
          ".webp": "image/webp", ".gif": "image/gif"}


def selected_drawables(svg):
    """Every drawable in the selection, groups opened up, once each."""
    result = []
    seen = set()

    def walk(items):
        for element in items:
            if id(element) in seen:
                continue
            seen.add(id(element))
            if isinstance(element, (inkex.Layer, inkex.Group)):
                walk(list(element))
            elif isinstance(element, _DRAWABLES):
                result.append(element)

    walk(list(svg.selection.values()))
    return result


def _inkscape_binary():
    """The Inkscape command lines to try, best first.

    The Inkscape that started the extension comes first, then what PATH
    offers, then the usual places.  A wrapper that cannot start here (an
    AppImage without FUSE, for instance) is skipped and the next one is tried
    before the render falls back to rsvg-convert.
    """
    candidates = []
    # the Inkscape that started this extension (its parent process)
    try:
        exe = os.readlink(f"/proc/{os.getppid()}/exe")
        if "inkscape" in os.path.basename(exe).lower():
            candidates.append(exe)
    except OSError:
        pass
    for name in ("inkscape", "inkscape.exe"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    candidates += ["/usr/bin/inkscape", "/usr/local/bin/inkscape",
                   "/snap/bin/inkscape", "/app/bin/inkscape"]
    seen, found = set(), []
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            found.append(candidate)
    return found


def _rsvg_binary():
    for name in ("rsvg-convert", "rsvg-convert.exe"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _source_bbox(sources, document_path):
    """Union of the sources' boxes in user units."""
    boxes = []
    for element in sources:
        box = None
        if isinstance(element, inkex.Image):
            box = sx.image_visible_box(element, document_path)
        if box is None:
            box = sx.element_bbox(element, document_path)
        if box is not None and box[2] > box[0] and box[3] > box[1]:
            boxes.append(box)
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


_MIME_TYPES = {mime: suffix for suffix, mime in _MIMES.items()}


def _embed_images(root, document_path, folder=None):
    """Make the render copy self-contained.

    With ``folder`` the pictures are written beside the render copy and only
    referenced by name: a base64 data URI lives in an XML attribute, and
    libxml2 refuses an attribute over 10 MB ("Huge input lookup", code 77), so
    a big picture inlined that way cannot be read back.
    """
    base = FilePath(document_path).parent if document_path else None
    counter = 0
    for element in root.iterdescendants():
        if not isinstance(element, inkex.Image):
            continue
        href = sx.image_href(element)
        if not href:
            continue
        data = None
        mime = None
        if href.startswith("data:"):
            if folder is None:
                continue
            head, _, payload = href.partition(",")
            mime = head[5:].split(";")[0] or "image/png"
            try:
                data = base64.b64decode(payload)
            except Exception:
                continue
        else:
            target = FilePath(href)
            if href.startswith("file:"):
                target = FilePath(href[5:])
            elif base is not None and not target.is_absolute():
                target = (base / href).resolve()
            if not target.is_file():
                continue
            mime = _MIMES.get(target.suffix.lower(), "image/png")
            try:
                data = target.read_bytes()
            except OSError:
                continue
        suffix = _MIME_TYPES.get(mime, ".png")
        if folder is None:
            payload = base64.b64encode(data).decode("ascii")
            element.set(sx.XLINK_HREF, f"data:{mime};base64,{payload}")
            element.attrib.pop(sx.SODIPODI_ABSREF, None)
            continue
        counter += 1
        name = f"image{counter}{suffix}"
        (folder / name).write_bytes(data)
        element.set(sx.XLINK_HREF, name)
        element.attrib.pop(sx.SODIPODI_ABSREF, None)


def _render_copy(svg, sources, document_path, folder=None):
    """A copy of the document showing only the sources, unchanged otherwise."""
    root = copy.deepcopy(svg)
    required = set()
    for element in sources:
        if element.get("id"):
            required.add(element.get("id"))
        for child in element.iterdescendants():
            if child.get("id"):
                required.add(child.get("id"))

    for element in root.iterdescendants():
        # drop every filter (shadows would enlarge the outline); this also
        # covers groups and layers, not just the selected leaves
        element.attrib.pop("filter", None)
        style = element.get("style") or ""
        if "filter:" in style:
            element.set("style", ";".join(
                part for part in style.split(";")
                if part and not part.strip().startswith("filter")))
        if isinstance(element, (inkex.Group, inkex.Layer)):
            continue
        if not isinstance(element, _DRAWABLES):
            continue
        if sx.is_definition(element):
            continue
        if element.get("id") not in required:
            style = element.get("style") or ""
            element.set("style", style.rstrip(";") + ";display:none")

    _embed_images(root, document_path, folder)
    return root


def _render_picture(render_path, png_path, page, dpi, inkscape):
    """Render the page with Inkscape itself when possible, else rsvg-convert.

    ``inkscape`` is the list of command lines to try (or one path); when one
    cannot run, the next is tried before rsvg-convert is used.
    """
    pixel_w = max(1, int(round(page[2] / 25.4 * dpi)))
    pixel_h = max(1, int(round(page[3] / 25.4 * dpi)))
    message = ""
    if isinstance(inkscape, str):
        inkscape = [inkscape]
    for binary in (inkscape or ()):
        base = [binary, str(render_path), "--export-type=png",
                f"--export-filename={png_path}", "--export-area-page",
                f"--export-dpi={dpi}", "--export-background-opacity=0"]
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("INKSCAPE_", "SELF_"))}
        # Inkscape 1.3+ registers its command line as a D-Bus application and
        # aborts with Gio::Error when the GUI already owns that name; SELF_CALL
        # makes the command line run as non-unique (an upstream workaround)
        env["SELF_CALL"] = "1"
        for extra in ([], [f"--app-id-tag=sticker-trace-{os.getpid()}"]):
            png_path.unlink(missing_ok=True)
            result = subprocess.run(base + extra, capture_output=True, text=True,
                                    env=env)
            if png_path.exists():
                return "inkscape", ""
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
            return "rsvg-convert", message[-400:]
        message = ((message + " " if message else "")
                   + (result.stderr or result.stdout or "").strip())
    return None, message[-400:]


def render_selection(svg, sources, document_path, threshold, dpi=300):
    """Render the selected objects and return their alpha mask in the document.

    ``{"mask": bool array, "x0": ..., "y0": ..., "scale_x": ..., "scale_y": ...}``
    where each mask pixel covers ``scale_x`` × ``scale_y`` user units starting
    at ``(x0, y0)``.
    """
    inkscape = _inkscape_binary()
    if not inkscape and _rsvg_binary() is None:
        raise inkex.AbortExtension(
            "Tracing a group of vectors, pictures and text needs Inkscape's "
            "command line program ('inkscape') or 'rsvg-convert' on the PATH"
        )
    box = _source_bbox(sources, document_path)
    page_index = 0
    if box is not None:
        centre_x = (box[0] + box[2]) / 2.0
        centre_y = (box[1] + box[3]) / 2.0
        for index in range(len(svg.namedview.get_pages())):
            page = sx.page_rect(svg, index)
            if (page[0] <= centre_x <= page[0] + page[2]
                    and page[1] <= centre_y <= page[1] + page[3]):
                page_index = index
                break
    page = sx.page_rect(svg, page_index)

    temporary = FilePath(tempfile.mkdtemp(prefix="sticker-trace-"))
    render_path = temporary / "render.svg"
    png_path = temporary / "render.png"
    try:
        render = _render_copy(svg, sources, document_path, temporary)
        render_path.write_bytes(inkex.etree.tostring(render))
        renderer, note = _render_picture(render_path, png_path, page, dpi,
                                         inkscape)
        if not png_path.exists():
            raise inkex.AbortExtension(
                "Could not render the selection"
                + (": " + note if note else
                   " (install rsvg-convert or check Inkscape)")
            )
        with Image.open(png_path) as image:
            alpha = np.asarray(image.convert("RGBA").getchannel("A"))
    finally:
        if not os.environ.get("STICKER_TRACE_KEEP"):
            shutil.rmtree(temporary, ignore_errors=True)
        else:
            inkex.errormsg(f"debug: kept {temporary}")

    solid = alpha >= 1
    rows = np.flatnonzero(solid.any(axis=1))
    cols = np.flatnonzero(solid.any(axis=0))
    if rows.size == 0:
        raise inkex.AbortExtension("The selection is empty; nothing to trace")
    top, bottom = int(rows[0]), int(rows[-1]) + 1
    left, right = int(cols[0]), int(cols[-1]) + 1
    scale_x = page[2] / alpha.shape[1]
    scale_y = page[3] / alpha.shape[0]
    return {
        "mask": alpha[top:bottom, left:right] >= threshold,
        "x0": page[0] + left * scale_x,
        "y0": page[1] + top * scale_y,
        "scale_x": scale_x,
        "scale_y": scale_y,
        "renderer": renderer,
        "renderer_note": note,
    }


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
    soft = core._gaussian(piece.astype(np.float32), 0.7)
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
    # filter:none so a shadow on the group does not cling to the background
    return f"fill:{color};stroke:none;filter:none"


def _into(parent):
    """Transform for a document-space path inserted into ``parent``.

    A group (or a layer) may carry a transform of its own; a path written in
    document coordinates would be moved a second time unless it is pulled back
    into the parent's coordinates first.
    """
    try:
        return sx.invert(parent.composed_transform())
    except ValueError:
        return Transform()


class StickerTrace(inkex.EffectExtension):
    def has_changed(self, ret):
        # inkex compares by serialising the whole document twice; this
        # extension always hands over its document, so skip that
        return True

    def add_arguments(self, pars):
        pars.add_argument("--pages", default="options")
        pars.add_argument("--threshold", type=int, default=128)
        pars.add_argument("--tolerance", type=int, default=16)
        pars.add_argument("--shadow", type=int, default=0)
        pars.add_argument("--separate", type=inkex.Boolean, default=False)
        pars.add_argument("--full_cut", type=inkex.Boolean, default=False)
        pars.add_argument("--cut", type=inkex.Boolean, default=True)
        pars.add_argument("--cut_offset", type=float, default=1.0)
        pars.add_argument("--bg", type=inkex.Boolean, default=False)
        pars.add_argument("--bg_offset", type=float, default=4.0)
        pars.add_argument("--bg_color", type=inkex.Color,
                          default=inkex.Color(0xFFFFFFFF))

    def _group_cuts_by_colour(self, cut_layer):
        """When the full cut is on, the Cut layer holds two groups: the green
        cut contours and the red full cuts, so each colour can be cut as one."""
        green = inkex.Group()
        green.set("id", self.svg.get_unique_id("cut-green"))
        green.set(inkex.addNS("label", "inkscape"), "Cut contours (green)")
        green.set(MADE_ATTR, "trace")
        red = inkex.Group()
        red.set("id", self.svg.get_unique_id("cut-red"))
        red.set(inkex.addNS("label", "inkscape"), "Full cut (red)")
        red.set(MADE_ATTR, "trace")
        greens, reds = [], []
        for child in list(cut_layer):
            if not isinstance(child, PathElement):
                continue
            style = child.get("style") or ""
            if CUT_GREEN in style:
                greens.append(child)
            elif CUT_COLOR in style:
                reds.append(child)
        if not greens and not reds:
            return
        if greens:
            cut_layer.append(green)
            for path in greens:
                green.append(path)
        if reds:
            cut_layer.append(red)
            for path in reds:
                red.append(path)

    def effect(self):
        sources = selected_drawables(self.svg)
        if not sources:
            raise inkex.AbortExtension(
                "Select one or more images (PNG/WebP/JPG) to trace, or a group "
                "of vectors, pictures and text to outline as one sticker"
            )
        images = [element for element in sources
                  if isinstance(element, inkex.Image)]
        mixed = len(images) != len(sources)

        cut_enabled = bool(self.options.cut)
        cut_offset = max(0.0, float(self.options.cut_offset))
        full_cut = bool(self.options.full_cut)
        printed = []
        if self.options.bg:
            printed.append((max(0.0, float(self.options.bg_offset)),
                            self.options.bg_color))
        if not cut_enabled and not printed and not full_cut:
            raise inkex.AbortExtension(
                "Nothing to draw: enable the cut contour or a printed background"
            )
        if cut_enabled and printed and printed[0][0] < cut_offset:
            inkex.errormsg(
                "Warning: the printed background is narrower than the cut "
                "contour, so no printed border shows outside the cut line."
            )
        cut_colour = CUT_GREEN if full_cut else CUT_COLOR
        requests = [("print", offset, color) for offset, color in printed]
        if cut_enabled:
            requests.append(("cut", cut_offset, None))
        if full_cut:
            # red: the whole sticker with its border, through the whole paper;
            # half a millimetre inside the background's edge so the cut
            # cannot leave white paper showing
            if printed:
                offset = max(0.0, printed[0][0] - FULL_CUT_INSET)
            else:
                offset = cut_offset      # no printed edge to keep clear of
            requests.append(("fullcut", offset, None))
        offsets = [offset for _, offset, _ in requests]

        if mixed:
            if self.options.separate:
                inkex.errormsg(
                    "A group of vectors, pictures and text is traced as one "
                    "sticker; \"Split into separate stickers\" is for images."
                )
            cut_layer = (sx.cut_layer(self.svg)
                         if (cut_enabled or full_cut) else None)
            self._trace_composition(
                sources, sx.document_path(self), requests, cut_layer,
                sx.uu_per_mm(self.svg) * 0.25, cut_colour)
            if full_cut and cut_layer is not None:
                self._group_cuts_by_colour(cut_layer)
            return

        cut_layer = sx.cut_layer(self.svg) if (cut_enabled or full_cut) else None
        cut_width = sx.uu_per_mm(self.svg) * 0.25
        document_path = sx.document_path(self)

        for image in images:
            if self.options.separate:
                self._place_pieces(image, document_path, offsets, requests,
                                   cut_layer, cut_width, cut_colour)
                continue
            marker = self.svg.get_unique_id("sticker")
            image.set(STICKER_ATTR, marker)
            mode, clip, paths = trace_contours(
                image, self.svg, document_path,
                self.options.threshold, self.options.tolerance, offsets,
                shadow=self.options.shadow)
            if clip is not None:
                sx.clip_to_path(image, str(clip))
            parent = image.getparent()
            into = _into(parent) if parent is not None else Transform()
            cut_into = _into(cut_layer) if cut_layer is not None else Transform()
            for (kind, _offset, color), path in zip(requests, paths):
                if path is None:
                    continue
                element = PathElement()
                element.set("id", self.svg.get_unique_id(
                    "cut" if kind in ("cut", "fullcut") else "background"))
                element.set(STICKER_ATTR, marker)
                element.set(MADE_ATTR, "trace")
                if kind in ("cut", "fullcut"):
                    element.set("d", str(path.transform(cut_into)))
                    element.set("style", CUT_STYLE.format(
                        color=cut_colour if kind == "cut" else CUT_COLOR,
                        width=cut_width))
                    cut_layer.append(element)
                else:
                    element.set("d", str(path.transform(into)))
                    element.set("style", _style(color))
                    image.addprevious(element)

        if full_cut and cut_layer is not None:
            self._group_cuts_by_colour(cut_layer)

    def _trace_composition(self, sources, document_path, requests, cut_layer,
                           cut_width, cut_colour=CUT_COLOR):
        """One contour around the whole selection, offsets from its silhouette."""
        # a rendered composition is clean: a low threshold keeps thin details
        # (a crane's rope, a hairline) complete — the 128 meant for pictures
        # cuts them into pieces
        rendered = render_selection(self.svg, sources, document_path,
                                    min(int(self.options.threshold), 8))
        has_text = any(isinstance(el, inkex.TextElement) or el.xpath(".//svg:text")
                       for el in sources)
        if has_text and rendered.get("renderer") == "rsvg-convert":
            detail = (rendered.get("renderer_note") or "").strip()
            inkex.errormsg(
                "Warning: the group contains text, but Inkscape's renderer was "
                "not available" + (f" ({detail[-200:]})" if detail else "")
                + ", so rsvg-convert drew it — the outline may follow a "
                "different font."
            )
        mask = rendered["mask"]
        if not mask.any():
            raise inkex.AbortExtension("The selection is empty; nothing to trace")
        scale = (rendered["scale_x"] + rendered["scale_y"]) / 2.0 or 1.0
        per_mm = sx.uu_per_mm(self.svg) / scale
        mask = core.smooth_mask(mask, max(0.5, 0.15 * per_mm))
        mask = core.fill_internal_holes(mask)

        def contour(grown, origin_x, origin_y):
            if not grown.any():
                return None
            data, potrace_transform = core.trace_mask(grown)
            path = Path(data)
            if potrace_transform:
                path = path.transform(Transform(potrace_transform))
            path = path.transform(Transform(translate=(origin_x, origin_y)))
            path = path.transform(Transform(
                scale=(rendered["scale_x"], rendered["scale_y"])))
            return path.transform(Transform(
                translate=(rendered["x0"], rendered["y0"])))

        # the artwork's own silhouette (no offset): a filter's shadow belongs
        # on the artwork, so it is clipped to this and cannot reach the border
        silhouette_mask = core.offset_masks(mask, [0.0])[0]

        def has_filter(element):
            style = element.get("style") or ""
            if element.get("filter"):
                return True
            for part in style.split(";"):
                part = part.strip()
                if part.startswith("filter:"):
                    value = part[7:].strip()
                    if value and value != "none":
                        return True
            return False

        # one distance transform serves every offset
        grown_masks = core.offset_masks(
            mask, [offset * per_mm for _kind, offset, _color in requests])

        marker = self.svg.get_unique_id("sticker")
        for element in sources:
            element.set(STICKER_ATTR, marker)

        # Drop shadows belong on the artwork: clip every filtered element to
        # the artwork's own silhouette so the shadow cannot reach the border.
        silhouette = contour(*silhouette_mask)
        if silhouette is not None:
            filtered = []
            seen_filter = set()
            for element in sources:
                node = element
                while node is not None and node.tag_name != "svg":
                    if id(node) not in seen_filter and has_filter(node):
                        seen_filter.add(id(node))
                        # a clip on text laid out on a path (textPath) moves
                        # the label in Inkscape; its shadow stays inside the
                        # artwork anyway, so leave it unclipped
                        on_path = (node.tag_name == "text"
                                   and node.xpath(".//svg:textPath"))
                        if not on_path:
                            filtered.append(node)
                    node = node.getparent()
            defs = self.svg.xpath(".//svg:defs")
            defs = defs[0] if defs else None
            if defs is None:
                defs = inkex.Defs()
                self.svg.insert(0, defs)
            clips = {}
            for element in filtered:
                # the clip lives in the element's own user space, the same one
                # its path data is written in (its transforms apply to both)
                try:
                    inverse = sx.invert(element.composed_transform())
                except ValueError:
                    continue
                key = (round(inverse.a, 6), round(inverse.b, 6),
                       round(inverse.c, 6), round(inverse.d, 6),
                       round(inverse.e, 4), round(inverse.f, 4))
                if key not in clips:
                    clip = ClipPath()
                    clip.set("id", self.svg.get_unique_id("artclip"))
                    clip.set("clipPathUnits", "userSpaceOnUse")
                    piece = PathElement()
                    piece.set("id", self.svg.get_unique_id("clipshape"))
                    piece.set("d", str(silhouette.transform(inverse)))
                    clip.append(piece)
                    defs.append(clip)
                    clips[key] = clip.get("id")
                element.set("clip-path", f"url(#{clips[key]})")

        first = min(sources, key=lambda element: (
            element.getparent().index(element)
            if element.getparent() is not None else 0))
        parent = first.getparent()
        if parent is None:
            parent = self.svg
        # the background goes outside any filtered group: it must not be
        # clipped by the artwork's clip nor inherit its shadow
        bg_parent, bg_before = parent, first
        node = parent
        while node is not None and node.tag_name != "svg":
            if has_filter(node) and node.getparent() is not None:
                bg_parent, bg_before = node.getparent(), node
            node = node.getparent()
        into = _into(bg_parent)
        cut_into = _into(cut_layer) if cut_layer is not None else Transform()
        position = bg_parent.index(bg_before)
        for (kind, offset, color), (grown, origin_x, origin_y) in zip(
                requests, grown_masks):
            path = contour(grown, origin_x, origin_y)
            if path is None:
                continue
            element = PathElement()
            element.set("id", self.svg.get_unique_id(
                "cut" if kind in ("cut", "fullcut") else "background"))
            element.set(STICKER_ATTR, marker)
            element.set(MADE_ATTR, "trace")
            if kind in ("cut", "fullcut"):
                element.set("d", str(path.transform(cut_into)))
                element.set("style", CUT_STYLE.format(
                    color=cut_colour if kind == "cut" else CUT_COLOR,
                    width=cut_width))
                cut_layer.append(element)
                continue
            element.set("d", str(path.transform(into)))
            element.set("style", _style(color))
            bg_parent.insert(position, element)
            position += 1

    def _place_pieces(self, image, document_path, offsets, requests, cut_layer,
                      cut_width, cut_colour=CUT_COLOR):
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

        cut_into = _into(cut_layer) if cut_layer is not None else Transform()
        for piece in pieces:
            marker = self.svg.get_unique_id("sticker")
            for (kind, _offset, color), path in zip(requests, piece["paths"]):
                if path is None:
                    continue
                element = PathElement()
                element.set("id", self.svg.get_unique_id(
                    "cut" if kind in ("cut", "fullcut") else "background"))
                element.set(STICKER_ATTR, marker)
                element.set(MADE_ATTR, "trace")
                if kind in ("cut", "fullcut"):
                    element.set("d", str(path.transform(cut_into)))
                    element.set("style", CUT_STYLE.format(
                        color=cut_colour if kind == "cut" else CUT_COLOR,
                        width=cut_width))
                    cut_layer.append(element)
                else:
                    element.set("d", str(path.transform(inverse)))
                    element.set("style", _style(color))
                    image.addprevious(element)
            art = _piece_image(piece)
            art.set(STICKER_ATTR, marker)
            art.transform = sx.compose(inverse, piece["matrix"])
            image.addprevious(art)
        parent.remove(image)


if __name__ == "__main__":
    StickerTrace().run()
