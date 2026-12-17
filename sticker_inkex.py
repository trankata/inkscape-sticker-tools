#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""inkex glue shared by the Sticker Tools extensions.

Image placement (the tricky part), document unit conversion, layers, page
bounds and bounding boxes that survive nested group transforms.
"""

from __future__ import annotations

import base64
import copy
import io
import re
import urllib.parse
from pathlib import Path

import inkex
import numpy as np
from inkex import Layer, Transform
from PIL import Image

XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
SODIPODI_ABSREF = "{http://sodipodi.sourceforge.net/DTD/sodipodi-0.0.dtd}absref"

_image_cache = {}
_visible_cache = {}


def compose(outer, inner):
    """Return the transform that applies ``inner`` first, then ``outer``."""
    try:
        return outer @ inner
    except TypeError:  # inkex < 1.4
        return outer * inner


def document_path(extension):
    """Path of the saved document, or None when it was never saved.

    ``InkscapeExtension.document_path`` is a classmethod in inkex 1.4 and a
    plain attribute in older versions; accept both.
    """
    value = getattr(extension, "document_path", None)
    if callable(value):
        try:
            value = value()
        except TypeError:
            value = None
    return value or None


def invert(matrix):
    """Inverse of an affine inkex Transform."""
    a, b, c, d, e, f = matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f
    determinant = a * d - b * c
    if abs(determinant) < 1e-12:
        raise ValueError("cannot invert a degenerate transform")
    return Transform((
        d / determinant, -b / determinant,
        -c / determinant, a / determinant,
        (c * f - d * e) / determinant,
        (b * e - a * f) / determinant,
    ))


def uu_per_mm(svg):
    """Document user units in one millimetre."""
    return float(svg.unittouu("1mm"))


def _length(element, name, default=0.0):
    value = element.get(name)
    if value is None:
        return float(default)
    try:
        return float(element.to_dimensionless(value))
    except (TypeError, ValueError):
        return float(default)


def image_href(image):
    for attr in (XLINK_HREF, "href", SODIPODI_ABSREF):
        value = image.get(attr)
        if value:
            return value
    return None


def _image_path(image, document_path):
    href = image_href(image)
    if not href:
        raise inkex.AbortExtension("An image has no href")
    path = Path(urllib.parse.unquote(href))
    if path.is_absolute() and path.exists():
        return path
    base = Path(document_path).parent if document_path else Path.cwd()
    candidate = path if path.is_absolute() else base / path
    if candidate.exists():
        return candidate
    absolute = image.get(SODIPODI_ABSREF)
    if absolute:
        candidate = Path(urllib.parse.unquote(absolute))
        if candidate.exists():
            return candidate
    raise inkex.AbortExtension(f"Image not found: {candidate}")


def load_image(image, document_path):
    """Open the image behind an <image> element as RGBA."""
    href = image_href(image)
    if not href:
        raise inkex.AbortExtension("An image has no href")
    if href.startswith("data:"):
        header, _, payload = href.partition(",")
        try:
            if ";base64" in header:
                raw = base64.b64decode(payload)
            else:
                raw = urllib.parse.unquote_to_bytes(payload)
            return Image.open(io.BytesIO(raw)).convert("RGBA")
        except Exception as exc:
            raise inkex.AbortExtension(f"Cannot read embedded image: {exc}")
    return Image.open(_image_path(image, document_path)).convert("RGBA")


def image_size(image, document_path):
    """Intrinsic pixel size of the image, cached for one run."""
    key = (image_href(image), str(document_path))
    if key not in _image_cache:
        with load_image(image, document_path) as im:
            _image_cache[key] = (float(im.width), float(im.height))
    return _image_cache[key]


def image_matrix(image, size):
    """Matrix from image pixels to the element's own user space.

    Honours x/y/width/height and preserveAspectRatio (default xMidYMid meet).
    """
    width, height = float(size[0]), float(size[1])
    x = _length(image, "x")
    y = _length(image, "y")
    w = _length(image, "width", width) or width
    h = _length(image, "height", height) or height

    scale_x, scale_y = w / width, h / height
    align, mode = "xMidYMid", "meet"
    parts = (image.get("preserveAspectRatio") or "").split()
    if parts:
        if parts[0] == "defer":
            parts = parts[1:]
        if parts:
            align = parts[0]
        if len(parts) > 1:
            mode = parts[1]

    empty_x = empty_y = 0.0
    if align != "none":
        scale = min(scale_x, scale_y) if mode != "slice" else max(scale_x, scale_y)
        scale_x = scale_y = scale
        empty_x = w - width * scale
        empty_y = h - height * scale

    off_x = {"xMin": 0.0, "xMid": empty_x / 2.0, "xMax": empty_x}.get(align[:4],
                                                                      empty_x / 2.0)
    off_y = {"YMin": 0.0, "YMid": empty_y / 2.0, "YMax": empty_y}.get(align[4:],
                                                                      empty_y / 2.0)
    return compose(
        Transform(translate=(x + off_x, y + off_y)),
        Transform(scale=(scale_x, scale_y)),
    )


def image_to_document(image, size):
    """Matrix from image pixels to document user units."""
    return compose(image.composed_transform(), image_matrix(image, size))


def _clip_reference(element):
    value = (element.get("clip-path") or "") + " " + (element.get("style") or "")
    match = re.search(r"url\(#([^)]+)\)", value)
    return match.group(1) if match else None


def _alpha_box(image, document_path, threshold=128):
    """Box of the non-transparent pixels, in document units, or None."""
    # the box is in document units, so it depends on where the image sits
    key = (
        image_href(image), str(document_path), image.get("transform") or "",
        image.get("x") or "", image.get("y") or "",
        image.get("width") or "", image.get("height") or "",
        image.get("preserveAspectRatio") or "",
    )
    if key in _visible_cache:
        return _visible_cache[key]
    box = None
    try:
        with load_image(image, document_path) as im:
            if "A" in im.getbands():
                alpha = np.asarray(im.getchannel("A"))
                if alpha.min() < 250:
                    ys, xs = np.nonzero(alpha >= threshold)
                    if len(xs):
                        matrix = image_to_document(image, im.size)
                        corners = [
                            matrix.apply_to_point(point)
                            for point in ((xs.min(), ys.min()), (xs.max() + 1, ys.min()),
                                          (xs.min(), ys.max() + 1),
                                          (xs.max() + 1, ys.max() + 1))
                        ]
                        xs_px = [point[0] for point in corners]
                        ys_px = [point[1] for point in corners]
                        box = (min(xs_px), min(ys_px), max(xs_px), max(ys_px))
    except Exception:
        box = None
    _visible_cache[key] = box
    return box


def image_visible_box(image, document_path):
    """Document-space box of what actually prints.

    An image element's rectangle often carries transparent padding, and an
    opaque image gets a clip path instead; both would otherwise inflate the
    sticker and break the spacing.  Returns None when the whole rectangle
    prints.
    """
    clip_id = _clip_reference(image)
    if clip_id:
        clip = image.root.getElementById(clip_id)
        if clip is not None and len(clip):
            try:
                path = clip[0].path.transform(image.composed_transform())
                box = path.bounding_box()
                return (box.left, box.top, box.right, box.bottom)
            except Exception:
                pass
    return _alpha_box(image, document_path)


def _image_bbox(image, document_path):
    try:
        size = image_size(image, document_path)
    except Exception:
        return None
    matrix = image_to_document(image, size)
    corners = [
        matrix.apply_to_point(point)
        for point in ((0, 0), (size[0], 0), (0, size[1]), (size[0], size[1]))
    ]
    xs = [point[0] for point in corners]
    ys = [point[1] for point in corners]
    return (min(xs), min(ys), max(xs), max(ys))


def _valid(box):
    if box is None:
        return None
    left, top, right, bottom = box
    if right - left <= 1e-9 or bottom - top <= 1e-9:
        return None                    # a line or a dot is not a sticker
    return (left, top, right, bottom)


def _transform_box(box, transform):
    """The axis-aligned box around ``box`` after ``transform``."""
    if transform is None:
        return box
    corners = [transform.apply_to_point(point)
               for point in ((box[0], box[1]), (box[2], box[1]),
                             (box[0], box[3]), (box[2], box[3]))]
    xs = [point[0] for point in corners]
    ys = [point[1] for point in corners]
    return (min(xs), min(ys), max(xs), max(ys))


def _node_bbox(node, document_path):
    """A leaf's box in document units (ancestor transforms applied)."""
    if isinstance(node, inkex.Image):
        return _image_bbox(node, document_path)
    try:
        path = node.path
    except Exception:
        path = None
    if path is not None:
        try:
            box = path.transform(node.composed_transform()).bounding_box()
            return (box.left, box.top, box.right, box.bottom)
        except Exception:
            pass
    try:
        box = node.bounding_box()
    except Exception:
        return None
    if box is None:
        return None
    return _transform_box((box.left, box.top, box.right, box.bottom),
                          node.composed_transform())


def element_bbox(element, document_path=None):
    """Axis-aligned bounding box in document units: (left, top, right, bottom).

    inkex's own bounding_box() ignores transformed ancestors (a scaled or
    moved group), so every leaf is measured through its composed transform.
    """
    boxes = []
    for node in element.iter():
        if len(node):
            continue
        box = _valid(_node_bbox(node, document_path))
        if box:
            boxes.append(box)
    if boxes:
        return (
            min(box[0] for box in boxes),
            min(box[1] for box in boxes),
            max(box[2] for box in boxes),
            max(box[3] for box in boxes),
        )
    box = _valid(_node_bbox(element, document_path))
    return box


def page_box(page, svg):
    """(left, top, width, height) of a page element in any inkex version."""
    try:
        box = page.bounding_box          # inkex 1.3 and newer
    except Exception:
        box = None
    if box is not None:
        return (box.left, box.top, box.width, box.height)

    def number(name, fallback):
        try:
            value = page.get(name, fallback)
            return float(value if value not in (None, "") else fallback)
        except (TypeError, ValueError):
            return float(fallback)

    return (number("x", 0.0), number("y", 0.0),
            number("width", svg.viewbox_width),
            number("height", svg.viewbox_height))


def page_rect(svg, index=0):
    """Rectangle of one page; inkex 1.2 has no get_page_bbox(index)."""
    try:
        pages = list(svg.namedview.get_pages())
    except Exception:
        pages = []
    if pages:
        index = max(0, min(int(index), len(pages) - 1))
        return page_box(pages[index], svg)
    return (0.0, 0.0, float(svg.viewbox_width), float(svg.viewbox_height))


def get_page_rect(svg):
    """Page rectangle in document user units: (x, y, width, height)."""
    getter = getattr(svg, "get_page_bbox", None)
    if getter is not None:
        try:
            bb = getter()
            if bb is not None and bb.width > 0 and bb.height > 0:
                return (bb.left, bb.top, bb.width, bb.height)
        except Exception:
            pass
    return (0.0, 0.0, float(svg.viewbox_width), float(svg.viewbox_height))


def find_layer(svg, label):
    wanted = label.strip().lower()
    for element in svg.iterdescendants():
        if isinstance(element, Layer) and (element.label or "").strip().lower() == wanted:
            return element
    return None


def _ensure_layer(svg, label):
    layer = find_layer(svg, label)
    if layer is None:
        layer = Layer.new(label)
        svg.append(layer)
    return layer


def cut_layer(svg):
    return _ensure_layer(svg, "Cut")


def mark_layer(svg):
    return _ensure_layer(svg, "Mark")


def clip_to_path(element, path_data):
    """Restrict ``element`` to ``path_data``, given in its own user space."""
    svg = element.root
    clip = inkex.ClipPath()
    clip.set_id(svg.get_unique_id("sticker-clip"))
    path = inkex.PathElement()
    path.set("d", path_data)
    clip.append(path)
    svg.defs.append(clip)
    element.set("clip-path", f"url(#{clip.get_id()})")
    return clip


SVG_NS = "http://www.w3.org/2000/svg"
_INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"
_SODIPODI_NS = "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"
_SODIPODI_OLD_NS = "http://sodipodi.sourceforge.net/DTD/sodipodi-0.0.dtd"
_NON_DRAWING = {
    f"{{{SVG_NS}}}{name}" for name in
    ("defs", "clipPath", "mask", "marker", "pattern", "symbol", "linearGradient",
     "radialGradient", "filter")
}


def is_definition(element):
    node = element.getparent()
    while node is not None:
        if node.tag in _NON_DRAWING:
            return True
        node = node.getparent()
    return False


_DRAWING_TAGS = {
    f"{{{SVG_NS}}}{name}" for name in
    ("image", "path", "rect", "circle", "ellipse", "line", "polyline",
     "polygon", "text", "use", "foreignObject")
}


def _local_name(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _namedview(root):
    """The sodipodi:namedview element, whatever namespace prefix it uses."""
    for element in root.iter():
        if _local_name(element.tag) == "namedview":
            return element
    return None


def _hidden_in_style(element):
    style = (element.get("style") or "").replace(" ", "")
    return "display:none" in style or "visibility:hidden" in style


def _has_drawables(root):
    """True when the (lxml) tree still contains visible drawing content."""
    for element in root.iter():
        if element.tag not in _DRAWING_TAGS:
            continue
        node = element.getparent()
        skip = False
        while node is not None:
            if node.tag in _NON_DRAWING or _hidden_in_style(node):
                skip = True
                break
            node = node.getparent()
        if not skip and not _hidden_in_style(element):
            return True
    return False


def sheet_folder(document_path):
    """Where the per-page files go, and the stem of their names.

    Next to the document when it has been saved.  A never-saved document has
    no folder of its own, so the files go to ``untitled_sheets`` on the
    Desktop (or in the home folder) instead of silently doing nothing.
    """
    if document_path:
        document = Path(document_path)
        return document.parent / f"{document.stem}_sheets", document.stem
    desktop = Path.home() / "Desktop"
    base = desktop if desktop.is_dir() else Path.home()
    return base / "untitled_sheets", "untitled"


def write_sheet_files(svg, document_path, page_rects):
    """Write one cut-ready SVG per page, next to the document.

    Every drawing on the page is kept; anything that belongs to another page
    (or lies outside every page) is dropped, so the cutter sees one sheet.
    """
    from lxml import etree

    folder, stem = sheet_folder(document_path)
    if len(page_rects) < 2:
        # one page needs no per-page copies; drop any left from earlier runs
        if folder.is_dir():
            for stale in folder.glob(f"{stem}_sheet*.svg"):
                try:
                    stale.unlink()
                except OSError:
                    pass
            try:
                folder.rmdir()
            except OSError:
                pass
        return []
    order = list(svg.iter())
    boxes = []
    for element in order:
        box = None
        if len(element) == 0 and not is_definition(element):
            try:
                box = element_bbox(element, document_path)
            except Exception:
                box = None
        boxes.append(box)

    written = []
    page_tags = set()
    for candidate in svg.iter():
        if _local_name(candidate.tag) == "page":
            page_tags.add(candidate.tag)
    page_tag = sorted(page_tags)[0] if page_tags else f"{{{_INKSCAPE_NS}}}page"
    namedview_tag = f"{{{_SODIPODI_NS}}}namedview"
    for index, (page_x, page_y, page_w, page_h) in enumerate(page_rects):
        # a deep copy, never a re-parse: a page-embedded picture can turn the
        # document into tens of megabytes and libxml2 refuses such input
        root = copy.deepcopy(svg)
        target = list(root.iter())
        for position, element in enumerate(target):
            box = boxes[position] if position < len(boxes) else None
            if box is None:
                continue
            inside = (box[2] > page_x and box[0] < page_x + page_w
                      and box[3] > page_y and box[1] < page_y + page_h)
            if not inside:
                parent = element.getparent()
                if parent is not None:
                    parent.remove(element)

        # bring the page to the origin: a page at 210,0 leaves the SVG with
        # an offset viewBox and the same page written with x="210" — Inkscape
        # then shows an empty page and printing/SkyCut see nothing
        if page_x or page_y:
            shift = f"translate({-page_x:g},{-page_y:g})"
            leftover = []
            for child in list(root):
                if _local_name(child.tag) in ("namedview", "defs", "metadata",
                                              "title", "desc", "style"):
                    continue
                if child.get(f"{{{_INKSCAPE_NS}}}groupmode") == "layer":
                    # move the layer itself: it stays a layer, not a group
                    existing = (child.get("transform") or "").strip()
                    child.set("transform",
                              f"{shift} {existing}" if existing else shift)
                else:
                    leftover.append(child)
            if leftover:
                wrapper = etree.Element(f"{{{SVG_NS}}}g")
                wrapper.set("id", "page-origin")
                wrapper.set("transform", shift)
                for child in leftover:
                    root.remove(child)
                    wrapper.append(child)
                root.append(wrapper)

        root.set("viewBox", f"0 0 {page_w:g} {page_h:g}")
        namedview = _namedview(root)
        if namedview is not None:
            for old in list(namedview):
                if _local_name(old.tag) == "page":
                    namedview.remove(old)
            page = etree.SubElement(namedview, page_tag)
            page.set("x", "0")
            page.set("y", "0")
            page.set("width", f"{page_w:g}")
            page.set("height", f"{page_h:g}")

        folder.mkdir(exist_ok=True)
        if not _has_drawables(root):
            continue                      # empty page: no file for it
        target_path = folder / f"{stem}_sheet{index + 1}.svg"
        target_path.write_bytes(etree.tostring(
            root, xml_declaration=True, encoding="UTF-8", standalone=False))
        written.append(target_path)

    # drop files of pages that no longer exist
    for stale in folder.glob(f"{stem}_sheet*.svg"):
        if stale not in written:
            try:
                stale.unlink()
            except OSError:
                pass
    return written


def apply_transform(element, matrix):
    """Apply ``matrix`` (document units) on top of the element's transform."""
    element.transform = compose(matrix, element.transform)


def translate(element, dx, dy):
    """Move an element by (dx, dy) in its parent's coordinate system."""
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return
    apply_transform(element, Transform(translate=(dx, dy)))
