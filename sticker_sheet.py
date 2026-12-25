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
import os
import random
import sys
import time
from pathlib import Path

import inkex
import numpy as np
from inkex import (Group, Image, Layer, PathElement, ShapeElement,
                   TextElement, Transform, Use)

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sticker_core as core
import sticker_inkex as sx
import sticker_nest


def _inside_mark_layer(element, mark):
    node = element.getparent()
    while node is not None:
        if node is mark:
            return True
        node = node.getparent()
    return False


def sheet_sources(svg):
    """Selection flattened to drawable objects, without the Mark layer.

    Layers and groups are opened up (the sticker marker lives on the leaves,
    not on the group, so a selected group has to arrive as its parts).  Text is
    a leaf even though it holds tspans.  Returns ``(sources, skipped_in_mark)``.
    """
    mark = sx.find_layer(svg, "Mark")
    sources = []
    skipped = []
    seen = set()

    def walk(element):
        if id(element) in seen:
            return
        seen.add(id(element))
        if isinstance(element, (Layer, Group)):
            for child in element:
                walk(child)
            return
        if mark is not None and _inside_mark_layer(element, mark):
            skipped.append((element, "inside the Mark layer"))
        else:
            sources.append(element)

    for element in svg.selection.values():
        walk(element)
    return sources, skipped


def _union(boxes):
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def _unit_box(element, document_path):
    """Where the sticker really is: images are measured by what prints."""
    if isinstance(element, inkex.Image):
        box = sx.image_visible_box(element, document_path)
        if box:
            return box
    return sx.element_bbox(element, document_path)


STICKER_ATTR = "data-sticker"
PLACED_ATTR = "data-sticker-placement"

# Tilts the nesting may use: upright and sideways, each leaning a little.
NEST_ANGLES = sorted({0.0, 90.0} | {
    (base + tilt) % 360.0
    for base in (0.0, 90.0)
    for tilt in (15.0, -15.0, 30.0, -30.0, 45.0, -45.0)
})


def document_sources(svg):
    """Every drawable in the document, without the Mark layer.

    Used by "arrange everything", where the selection does not matter.  Only
    real drawing elements are taken; the named view, pages, guides, defs and
    the Mark layer are ignored.
    """
    mark = sx.find_layer(svg, "Mark")
    sources = []
    skipped = []
    for element in svg.iterdescendants():
        if isinstance(element, (Layer, Group)):
            continue
        if element.tag_name == "tspan":
            continue                      # part of its text, never a sticker
        if isinstance(element, TextElement):
            if sx.is_definition(element):
                continue
            if mark is not None and _inside_mark_layer(element, mark):
                skipped.append((element, "inside the Mark layer"))
                continue
            sources.append(element)
            continue
        if not isinstance(element, (ShapeElement, Image, Use)):
            continue
        if len(element):
            continue
        if sx.is_definition(element):
            continue
        if mark is not None and _inside_mark_layer(element, mark):
            skipped.append((element, "inside the Mark layer"))
            continue
        sources.append(element)
    return sources, skipped


def _in_cut_layer(element):
    """True when the element sits in a layer called ``Cut``."""
    node = element.getparent()
    while node is not None:
        if isinstance(node, Layer):
            return (node.label or "").strip().lower() == "cut"
        node = node.getparent()
    return False


def _overlap(a, b):
    return a[2] > b[0] and a[0] < b[2] and a[3] > b[1] and a[1] < b[3]


_LINK_ATTRS = (
    "{http://www.w3.org/1999/xlink}href",
    "href",
    "{http://www.inkscape.org/namespaces/inkscape}href",
)


def linked_followers(elements):
    """Elements whose shape follows another element of the same sticker.

    A linked offset (or clone) copies what it points at, and a text laid out
    on a path is placed along that path.  Such an element must not be moved on
    its own: Inkscape recomputes it from the thing it points at, so moving
    both moves it twice.
    """
    by_id = {}
    for element in elements:
        element_id = element.get("id")
        if element_id:
            by_id[element_id] = element
    followers = set()
    for element in elements:
        element_id = element.get("id")
        for attr in _LINK_ATTRS:
            reference = element.get(attr)
            if (reference and reference.startswith("#")
                    and reference[1:] in by_id
                    and reference[1:] != element_id):
                followers.add(id(element))
                break
    for element in elements:
        for text_path in element.xpath(".//svg:textPath"):
            reference = (text_path.get(_LINK_ATTRS[0])
                         or text_path.get("href") or "")
            if reference.startswith("#") and reference[1:] in by_id:
                followers.add(id(by_id[reference[1:]]))
    return followers


def remap_references(node, mapping):
    """Point references inside a copy at that copy's own elements."""
    for element in node.iter():
        for attr in _LINK_ATTRS:
            reference = element.get(attr)
            if (reference and reference.startswith("#")
                    and reference[1:] in mapping):
                element.set(attr, "#" + (mapping[reference[1:]].get("id") or ""))


def _group_effect(node):
    """True when a group carries an effect that belongs to the group as a whole.

    A clip path or mask lives in the group's own coordinate space.  A filter
    (Drop Shadow) is rendered over the group's bounding box: leave the copies
    in one filtered group and that box grows with the whole sheet, so Inkscape
    renders the effect at a low resolution.
    """
    if not isinstance(node, Group):
        return False
    style = node.get("style") or ""
    if (node.get("clip-path") or node.get("mask")
            or "clip-path:" in style or "mask:" in style):
        return True
    if node.get("filter"):
        return True
    for part in style.split(";"):
        part = part.strip()
        if part.startswith("filter:"):
            value = part[7:].strip()
            if value and value != "none":
                return True
    return False


def _effect_group(element):
    """Outermost ancestor group whose effect must move with its content."""
    best = None
    node = element.getparent()
    while node is not None and node.tag_name != "svg":
        if _group_effect(node):
            best = node
        node = node.getparent()
    return best


def _collapse_clipped(elements):
    """Move clipped groups as a whole instead of their parts.

    The marker moves to the group as well (and off its parts), so the group is
    what gets duplicated and renamed.
    """
    result = []
    seen = set()
    for element in elements:
        group = _effect_group(element)
        if group is not None:
            markers = {node.get(STICKER_ATTR)
                       for node in group.iterdescendants()
                       if node.get(STICKER_ATTR)}
            if element.get(STICKER_ATTR):
                markers.add(element.get(STICKER_ATTR))
            if len(markers) > 1:
                group = None
        target = group if group is not None else element
        if id(target) in seen:
            continue
        seen.add(id(target))
        if group is not None:
            marker = target.get(STICKER_ATTR)
            if not marker:
                marker = element.get(STICKER_ATTR)
                if marker:
                    target.set(STICKER_ATTR, marker)
            if marker:
                for node in target.iterdescendants():
                    node.attrib.pop(STICKER_ATTR, None)
        result.append(target)
    return result


def _unit_has_artwork(elements):
    """True when a unit holds more than cutting contours (groups included)."""
    for element in elements:
        if _in_cut_layer(element):
            continue
        if isinstance(element, (Image, TextElement, ShapeElement)):
            return True
        for node in element.iterdescendants():
            if (_in_cut_layer(node) or node.tag_name == "tspan"):
                continue
            if isinstance(node, (Image, TextElement, ShapeElement)):
                return True
    return False


def _boxes_match(a, b, share=0.85):
    """Two boxes that describe practically the same sticker."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return False
    overlap = width * height
    smaller = min((a[2] - a[0]) * (a[3] - a[1]),
                  (b[2] - b[0]) * (b[3] - b[1]))
    return smaller > 0 and overlap / smaller >= share


def drop_stale_contours(units):
    """Tidy up contour-only units that sit on a real sticker.

    A cutting contour that ended up in a marker group of its own (an old trace,
    a different marker) becomes a sticker kind without artwork.  If the sticker
    it lies on already has a contour of its own, the extra one is removed; if
    not, the contour is simply returned to that sticker so it is repeated with
    it.  A contour standing alone is left untouched.

    Returns ``(units, removed, merged)``.
    """
    real = [index for index, (elements, _box) in enumerate(units)
            if _unit_has_artwork(elements)]
    has_cut = {index: any(_in_cut_layer(el) for el in units[index][0])
               for index in real}
    removed = 0
    merged = 0
    dropped = set()
    for index, (elements, box) in enumerate(units):
        if index in real:
            continue
        match = next((other for other in real
                      if _boxes_match(box, units[other][1])), None)
        if match is None:
            continue
        if has_cut[match]:
            for element in elements:
                parent = element.getparent()
                if parent is not None:
                    parent.remove(element)
            removed += 1
        else:
            members, other_box = units[match]
            units[match] = (members + elements,
                            (min(other_box[0], box[0]), min(other_box[1], box[1]),
                             max(other_box[2], box[2]), max(other_box[3], box[3])))
            has_cut[match] = True
            merged += 1
        dropped.add(index)
    kept = [unit for index, unit in enumerate(units) if index not in dropped]
    return kept, removed, merged


def sticker_units(sources, document_path):
    """Group the selection into stickers.

    Artwork traced by Sticker Tools carries a ``data-sticker`` marker on its
    picture, printed background and cut contour, which keeps them together even
    when their outlines touch.  Everything else is grouped by overlapping
    bounding boxes.

    Returns ``[(elements, (left, top, right, bottom)), ...]`` ordered left to
    right, top to bottom.
    """
    marked = {}
    plain = []
    for element in sources:
        marker = element.get(STICKER_ATTR)
        if marker:
            marked.setdefault(marker, []).append(element)
        else:
            plain.append(element)

    units = []
    for elements in marked.values():
        known = []
        blind = []
        for element in elements:
            box = _unit_box(element, document_path)
            if box:
                known.append((element, box))
            else:
                blind.append(element)
        if not known:
            continue
        # one marker can end up on more than one sticker (Ctrl+D keeps it):
        # parts that overlap belong to the same sticker, separated ones do not
        for position, indices in enumerate(
                core.cluster_boxes([box for _, box in known])):
            cluster = [known[index][0] for index in indices]
            boxes = [known[index][1] for index in indices]
            if position == 0 and blind:
                cluster = blind + cluster
            units.append((cluster, _union(boxes)))

    boxes = [_unit_box(el, document_path) for el in plain]
    known = [(box, element) for box, element in zip(boxes, plain) if box]
    unmeasured = [el for box, el in zip(boxes, plain) if not box]

    # A cutting contour is one sticker by definition, so stickers are built
    # around their contours and never merge two contours into one unit.
    cuts = [(element, box) for box, element in known if _in_cut_layer(element)]
    loose = [(box, element) for box, element in known if not _in_cut_layer(element)]
    attached = {cut: [] for cut, _ in cuts}
    leftovers = []
    for box, element in loose:
        best = None
        for cut, cut_box in cuts:
            if not _overlap(box, cut_box):
                continue
            area = max(1e-9, (box[2] - box[0]) * (box[3] - box[1]))
            cover_x = max(0.0, min(box[2], cut_box[2]) - max(box[0], cut_box[0]))
            cover_y = max(0.0, min(box[3], cut_box[3]) - max(box[1], cut_box[1]))
            inside = (box[0] >= cut_box[0] - 1e-6
                      and box[1] >= cut_box[1] - 1e-6
                      and box[2] <= cut_box[2] + 1e-6
                      and box[3] <= cut_box[3] + 1e-6)
            cut_area = (cut_box[2] - cut_box[0]) * (cut_box[3] - cut_box[1])
            # its own contour surrounds it and is the tightest one around it
            key = (0 if inside else 1, -cover_x * cover_y / area, cut_area)
            if best is None or key < best[0]:
                best = (key, cut)
        if best is None:
            leftovers.append((box, element))
        else:
            attached[best[1]].append((box, element))
    for cut, cut_box in cuts:
        members = [cut] + [element for _, element in attached[cut]]
        members_boxes = [cut_box] + [box for box, _ in attached[cut]]
        units.append((members, _union(members_boxes)))

    for indices in core.cluster_boxes([box for box, _ in leftovers]):
        elements = [leftovers[index][1] for index in indices]
        units.append((elements, _union([leftovers[index][0] for index in indices])))

    units = [(_collapse_clipped(elements), box) for elements, box in units]
    units.sort(key=lambda unit: (round(unit[1][1], 6), round(unit[1][0], 6)))
    return units, unmeasured



def _flatten_subpath(subpath, steps=10):
    """Cubic superpath nodes to a polyline."""
    points = []
    for index in range(len(subpath) - 1):
        start = subpath[index][1]
        c1 = subpath[index][2]
        end = subpath[index + 1][1]
        c2 = subpath[index + 1][0]
        for step in range(steps):
            t = step / steps
            a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
            points.append((a * start[0] + b * c1[0] + c * c2[0] + d * end[0],
                           a * start[1] + b * c1[1] + c * c2[1] + d * end[1]))
    end = subpath[-1][1]
    points.append((end[0], end[1]))
    return points


def _in_cut(element):
    node = element.getparent()
    while node is not None:
        if isinstance(node, Layer):
            return (node.label or "").strip().lower() == "cut"
        node = node.getparent()
    return False


def silhouette_mask(elements, box, cell, document_path=None):
    """The sticker as a boolean grid at ``cell`` user units per pixel.

    Every part counts: filled shapes, cutting contours and the ink of images,
    so the silhouette is what really gets printed and cut.
    """
    from PIL import Image as PILImage, ImageDraw
    width = max(1, int(round((box[2] - box[0]) / cell)))
    height = max(1, int(round((box[3] - box[1]) / cell)))
    total = np.zeros((height, width), dtype=bool)

    def raster(polygon):
        image = PILImage.new("1", (width, height), 0)
        ImageDraw.Draw(image).polygon(polygon, fill=1)
        return np.asarray(image, dtype=bool)

    def add_path(element, holes):
        try:
            path = element.path.transform(element.composed_transform())
        except Exception:
            return
        region = np.zeros((height, width), dtype=bool)
        for subpath in path.to_superpath():
            polygon = [((x - box[0]) / cell, (y - box[1]) / cell)
                       for x, y in _flatten_subpath(subpath)]
            if len(polygon) < 3:
                continue
            piece = raster(polygon)
            if holes:
                region ^= piece
            else:
                region |= piece
        total[:] |= region

    paths = [element for element in elements if isinstance(element, PathElement)]
    for element in paths:
        if _in_cut(element):
            continue
        style = (element.get("style") or "").replace(" ", "")
        if "fill:none" in style or "fill:url(" in style:
            continue
        add_path(element, holes=True)
    for element in paths:
        if _in_cut(element):
            add_path(element, holes=False)

    for element in elements:
        if not isinstance(element, inkex.Image):
            continue
        try:
            with sx.load_image(element, document_path) as image:
                mode, ink = core.image_mask(image, 128, 16)
                if mode == "colour":
                    ink = core.smooth_mask(ink, 1.0)
                ink = core.fill_internal_holes(ink)
                size = image.size
        except Exception:
            continue
        if not ink.any():
            continue
        matrix = sx.image_to_document(element, size)   # image px -> document
        grid = sx.compose(Transform(translate=(-box[0] / cell, -box[1] / cell),
                                    scale=(1.0 / cell, 1.0 / cell)), matrix)
        try:
            inverse = sx.invert(grid)                  # document -> image px
        except ValueError:
            continue
        coefficients = (inverse.a, inverse.c, inverse.e,
                        inverse.b, inverse.d, inverse.f)
        source = PILImage.fromarray((ink * 255).astype("uint8"))
        warped = source.transform(
            (width, height), PILImage.AFFINE, coefficients,
            resample=PILImage.NEAREST, fillcolor=0)
        total[:] |= np.asarray(warped) > 127

    for element in elements:
        if element in paths or isinstance(element, inkex.Image):
            continue
        try:
            element_box = sx.element_bbox(element, document_path)
        except Exception:
            continue
        if not element_box:
            continue
        left = int(max(0, (element_box[0] - box[0]) / cell))
        top = int(max(0, (element_box[1] - box[1]) / cell))
        right = int(min(width, (element_box[2] - box[0]) / cell + 0.5))
        bottom = int(min(height, (element_box[3] - box[1]) / cell + 0.5))
        if right > left and bottom > top:
            total[top:bottom, left:right] = True

    if not total.any():
        total[:] = True
    return total


def _rotation_matrix(centre_x, centre_y, angle):
    return sx.compose(
        Transform(translate=(centre_x, centre_y)),
        sx.compose(Transform(rotate=(angle,)),
                   Transform(translate=(-centre_x, -centre_y))))


def _placement_angle(box, mask_box, x, y, angle, width, height):
    """Transform that puts a sticker, turned by angle, with its mask at (x,y)."""
    centre_x = (mask_box[0] + mask_box[2]) / 2.0
    centre_y = (mask_box[1] + mask_box[3]) / 2.0
    left = x + width / 2.0 - centre_x
    top = y + height / 2.0 - centre_y
    return sx.compose(Transform(translate=(left, top)),
                      _rotation_matrix(centre_x, centre_y, angle))


def undo_placements(elements):
    """Put the stickers back as they were before the last sheet run.

    A run records the transform each sticker had before it placed it in
    PLACED_ATTR; without undoing it a second run would measure the turned
    sticker (its bigger bounding box) and turn it again, so every run would
    drift.  Restoring the old transform also works on a page file, whose
    layer is translated.
    """
    for element in elements:
        if PLACED_ATTR not in element.attrib:
            continue
        text = element.attrib.pop(PLACED_ATTR)
        try:
            element.transform = inkex.Transform(text)
        except Exception:
            continue


def _placement(box, x, y, rotated):
    """Put a sticker's bounding box at (x, y), optionally turned 90 degrees."""
    left, top, right, bottom = box
    base = Transform(translate=(-left, -top))
    if not rotated:
        return sx.compose(Transform(translate=(x, y)), base)
    turned = sx.compose(Transform(rotate=(90,)), base)
    corners = [
        turned.apply_to_point(point)
        for point in ((left, top), (right, top), (left, bottom),
                      (right, bottom))
    ]
    return sx.compose(
        Transform(translate=(x - min(p[0] for p in corners),
                             y - min(p[1] for p in corners))),
        turned)


def balanced_layout(pages, sizes, area_w, area_h, gap_x, gap_y, wanted, rotate,
                    strategy="shelf"):
    """Spread the stickers over ``pages`` pages with similar total area.

    Tried from the fewest pages up, so the result uses no more pages than the
    greedy packing and no page ends up nearly empty.  Returns None when an even
    share cannot be packed.
    """
    if pages < 2:
        return None
    for parts in range(2, pages + 1):
        groups = core.partition_by_area(sizes, parts)
        layout = []
        for group in groups:
            packed = core.pack_pages([sizes[i] for i in group], area_w, area_h,
                                     gap_x=gap_x, gap_y=gap_y, columns=wanted,
                                     rotate=rotate, strategy=strategy)
            if len(packed) != 1:
                layout = None
                break
            layout.append([(group[position], x, y, w, h, turned)
                           for position, (_, x, y, w, h, turned)
                           in enumerate(packed[0])])
        if layout is not None:
            return layout
    return None


def _describe(element):
    """Human readable element: tag, id, layer and position."""
    layer = element.getparent()
    label = "?"
    while layer is not None:
        if isinstance(layer, Layer):
            label = (layer.label or "").strip() or "(unnamed)"
            break
        layer = layer.getparent()
    box = None
    try:
        word = element.bounding_box()
        box = word
    except Exception:
        box = None
    position = ""
    if box is not None:
        position = (f" at {box.left:.1f},{box.top:.1f}"
                    f" ({box.right - box.left:.1f}x{box.bottom - box.top:.1f} mm)")
    return (f"{element.tag_name} id={(element.get('id') or '?')!r}"
            f" in layer {label!r}{position}")


class StickerSheet(inkex.EffectExtension):

    def has_changed(self, ret):
        # inkex compares by serialising the whole document twice; the sheet
        # always hands over its document, so skip that
        return True
    def add_arguments(self, pars):
        pars.add_argument("--pages", default="options")
        pars.add_argument("--copies", type=int, default=20)
        pars.add_argument("--columns", type=int, default=0)
        pars.add_argument("--gap_x", type=float, default=3.0)
        pars.add_argument("--gap_y", type=float, default=3.0)
        pars.add_argument("--margin", type=float, default=8.0)
        pars.add_argument("--page", type=int, default=1)
        pars.add_argument("--page_flow", default="beside")
        pars.add_argument("--rotate", type=inkex.Boolean, default=True)
        pars.add_argument("--save_files", type=inkex.Boolean, default=True)
        pars.add_argument("--all_objects", type=inkex.Boolean, default=False)
        pars.add_argument("--nest", type=inkex.Boolean, default=False)
        pars.add_argument("--fill", type=inkex.Boolean, default=True)

    def effect(self):
        if self.options.all_objects:
            sources, in_mark = document_sources(self.svg)
            if not sources:
                raise inkex.AbortExtension(
                    "No artwork found in the document"
                )
        else:
            sources, in_mark = sheet_sources(self.svg)
            if not sources:
                raise inkex.AbortExtension(
                    "Select the stickers to repeat: the artwork together with "
                    "its red Cut contour and printed background (a rubber-band "
                    "selection around them does that), or tick \"Arrange "
                    "everything in the document\""
                )

        document_path = sx.document_path(self)
        undo_placements(sources)
        units, unmeasured = sticker_units(sources, document_path)
        self._report_skipped(in_mark, unmeasured, document_path)
        if not units:
            raise inkex.AbortExtension("The selection has no visible size")

        units, removed_contours, merged_contours = drop_stale_contours(units)
        if removed_contours:
            inkex.errormsg(
                "Removed %d old cutting contour(s) that had no artwork of "
                "their own but sat on a sticker (leftovers of an earlier "
                "trace)." % removed_contours)
        if merged_contours:
            inkex.errormsg(
                "Returned %d cutting contour(s) to the sticker they lie on "
                "(they had a different marker) so they repeat with it."
                % merged_contours)
        kinds = len(units)
        bare = [unit for unit in units
                if all(_in_cut_layer(el) for el in unit[0])]
        if bare:
            inkex.errormsg(
                f"Warning: {len(bare)} of {kinds} sticker kinds have only a "
                "cutting contour and no artwork — probably an old contour "
                "left from an earlier trace. Delete it (or trace again so the "
                "contour and the artwork share one sticker marker)."
            )
        copies = max(1, int(self.options.copies))
        total = kinds * copies
        sizes = []
        for cell in range(total):
            _, box = units[cell % kinds]
            sizes.append((box[2] - box[0], box[3] - box[1]))
        if any(width <= 0 or height <= 0 for width, height in sizes):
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
        wanted = columns if columns > 0 else 0

        rotate = bool(self.options.rotate)

        def plain_layout():
            strategy = "shelf" if wanted else "skyline"
            rng = random.Random(1234)
            attempts = 16 if total <= 60 else 4
            orders = [list(range(total))]
            for _ in range(attempts - 1):
                order = list(range(total))
                rng.shuffle(order)
                orders.append(order)

            def pack(limit):
                """The best packing over a few sticker orders (fewest pages)."""
                best = None
                for order in orders:
                    reordered = [sizes[index] for index in order]
                    try:
                        pages = core.pack_pages(
                            reordered, area_w, area_h, gap_x=gap_x,
                            gap_y=gap_y, columns=limit, rotate=rotate,
                            strategy=strategy)
                    except ValueError:
                        if not wanted:
                            raise
                        continue
                    pages = [[(order[entry[0]],) + tuple(entry[1:])
                              for entry in page] for page in pages]
                    score = (len(pages), max(len(page) for page in pages))
                    if best is None or score < best[0]:
                        best = (score, pages)
                if best is None:
                    raise ValueError("The stickers do not fit any page")
                return best[1]

            try:
                try:
                    result = pack(wanted)
                except ValueError:
                    if not wanted:
                        raise
                    result = pack(0)
            except ValueError as exc:
                raise inkex.AbortExtension(str(exc))
            pages_used = len(result)
            if pages_used > 1 and total <= 150 and not self.options.fill:
                even = balanced_layout(pages_used, sizes, area_w, area_h,
                                       gap_x, gap_y, wanted, rotate, strategy)
                if even is not None and len(even) <= pages_used:
                    result = even
            return result

        nest = bool(self.options.nest)
        mask_boxes = None
        if nest:
            # A coarser grid is several times faster and packs just as well
            # once there are many stickers to place; with a few stickers the
            # finer grid costs little.
            cell_size = (1.0 if total >= 8 else 0.5) * mm
            kind_masks = [silhouette_mask(elements, unit_box, cell_size,
                                          document_path)
                          for elements, unit_box in units]
            angles = list(NEST_ANGLES)
            mask_boxes = []
            for (elements, unit_box), mask in zip(units, kind_masks):
                ys, xs = np.nonzero(mask)
                mask_boxes.append((
                    unit_box[0] + xs.min() * cell_size,
                    unit_box[1] + ys.min() * cell_size,
                    unit_box[0] + (xs.max() + 1) * cell_size,
                    unit_box[1] + (ys.max() + 1) * cell_size))
            cell_masks = [kind_masks[cell % kinds] for cell in range(total)]
            gap = max(gap_x, gap_y)
            cols = max(1, int(math.floor(area_w / cell_size + 1e-9)))
            rows = max(1, int(math.floor(area_h / cell_size + 1e-9)))
            gap_cells = max(0, int(round(gap / cell_size)))
            # rotations and their FFTs are prepared once and reused by every
            # placement order
            kind_prepared = sticker_nest.prepare_masks(
                kind_masks, angles, cols, rows, gap_cells)
            cell_prepared = [kind_prepared[cell % kinds] for cell in range(total)]

            def nested_best(masks_in, prepared_in, needed, attempts):
                """Try placement orders (in parallel); stop once fewest pages."""
                rng = random.Random(1234)
                count = len(masks_in)
                orders = [list(range(count))]
                for _ in range(attempts - 1):
                    order = list(range(count))
                    rng.shuffle(order)
                    orders.append(order)
                workers = os.cpu_count() or 1
                best_layout = None
                best_score = None
                stale = 0
                for start in range(0, len(orders), workers):
                    batch = orders[start:start + workers]
                    layouts = sticker_nest.run_orders(
                        masks_in, prepared_in, cell_size, area_w, area_h, gap,
                        angles, batch, workers=workers)
                    for order, trial_layout in zip(batch, layouts):
                        score = (len(trial_layout),
                                 max(len(page) for page in trial_layout))
                        if best_score is None or score < best_score:
                            best_score = score
                            best_layout = [
                                [(order[entry[0]],) + tuple(entry[1:])
                                 for entry in page] for page in trial_layout]
                            stale = 0
                        else:
                            stale += 1
                        if best_score[0] <= needed or stale >= 12:
                            return best_layout
                return best_layout

            attempts = 60 if total <= 30 else (16 if total <= 60 else 6)
            if copies > 1:
                # a page with one of each kind can simply be repeated per copy
                kinds_area = (sum(float(mask.sum()) for mask in kind_masks)
                              * cell_size * cell_size)
                single = None
                if kinds_area <= area_w * area_h:
                    single = nested_best(kind_masks, kind_prepared, 1,
                                         attempts)
                if single is not None and len(single) == 1:
                    layout = []
                    for copy in range(copies):
                        layout.append([
                            (entry[0] + copy * kinds,) + tuple(entry[1:])
                            for entry in single[0]])
                else:
                    needed = max(1, int(math.ceil(
                        sum(float(mask.sum()) for mask in cell_masks)
                        * cell_size * cell_size / (area_w * area_h))))
                    layout = nested_best(cell_masks, cell_prepared, needed,
                                         attempts)
            else:
                needed = max(1, int(math.ceil(
                    sum(float(mask.sum()) for mask in cell_masks)
                    * cell_size * cell_size / (area_w * area_h))))
                layout = nested_best(cell_masks, cell_prepared, needed,
                                     attempts)

            if len(layout) > 1 and total <= 150 and not self.options.fill:
                areas = [float(mask.sum()) for mask in kind_masks]
                cell_areas = [(areas[cell % kinds], 1.0) for cell in range(total)]
                for parts in range(2, len(layout) + 1):
                    groups = core.partition_by_area(cell_areas, parts)
                    pages_try = []
                    ok = True
                    for group in groups:
                        subset = [cell_masks[cell] for cell in group]
                        try:
                            nested = sticker_nest.nest_pages(
                                subset, cell_size, area_w, area_h, gap, angles)
                        except ValueError:
                            ok = False
                            break
                        if len(nested) != 1:
                            ok = False
                            break
                        pages_try.append([
                            (group[entry[0]],) + tuple(entry[1:])
                            for entry in nested[0]])
                    if ok:
                        layout = pages_try
                        break
            # nesting must not cost pages: if the plain packing is tighter,
            # keep it (nesting is only worth it when it actually helps)
            plain = plain_layout()
            if len(plain) < len(layout):
                layout = plain
                nest = False
        else:
            layout = plain_layout()
        pages = len(layout)
        layout_kind = "nest" if nest else "plain"
        if nest:
            centred = []
            for group in layout:
                used_w = max(entry[1] + entry[4] for entry in group)
                used_h = max(entry[2] + entry[5] for entry in group)
                left = min(entry[1] for entry in group)
                top = min(entry[2] for entry in group)
                shift_x = (area_w - used_w) / 2.0 - left
                shift_y = (area_h - used_h) / 2.0 - top
                centred.append([
                    (entry[0], entry[1] + shift_x, entry[2] + shift_y)
                    + tuple(entry[3:]) for entry in group])
            layout = centred
        start_page = max(1, int(self.options.page))
        first_index = start_page - 1
        last_index = first_index + pages - 1
        existing = len(self.svg.namedview.get_pages())
        if last_index >= existing:
            if not hasattr(self.svg.namedview, "new_page"):
                raise inkex.AbortExtension(
                    "Several pages need Inkscape 1.2 or newer"
                )
            flow = str(self.options.page_flow or "beside")
            for index in range(existing, last_index + 1):
                if index == 0:
                    page_left, page_top = page_x, page_y
                else:
                    previous = self._page_rect(index - 1)
                    if flow == "below":
                        page_left = previous[0]
                        page_top = previous[1] + previous[3]
                    else:
                        page_left = previous[0] + previous[2]
                        page_top = previous[1]
                self.svg.namedview.new_page(
                    f"{page_left:g}", f"{page_top:g}",
                    f"{page_w:g}", f"{page_h:g}")

        # Absolute top-left corner of every sticker, page by page.
        cell_origins = [None] * total
        for page_offset, group in enumerate(layout):
            left, top, _width, _height = self._page_rect(first_index + page_offset)
            for entry in group:
                index, px, py = entry[0], entry[1], entry[2]
                if nest:
                    _index, _px, _py, angle, width, height = entry
                    cell_origins[index] = (left + margin + px, top + margin + py,
                                           angle, width, height)
                else:
                    _index, _px, _py, _w, _h, turned = entry
                    cell_origins[index] = (left + margin + px, top + margin + py,
                                           turned)

        initial = {}
        for elements, _box in units:
            for element in elements:
                initial[element] = element.transform

        def placed_transform(element, matrix):
            """``matrix`` (document space) applied through the element's parent.

            The element's transform lives in its parent's coordinates; a parent
            with a scale or a move would otherwise act on the placed sticker a
            second time.
            """
            own = sx.compose(matrix, initial[element])
            parent = element.getparent()
            if parent is None:
                return own
            try:
                parent_matrix = parent.composed_transform()
                inverse = sx.invert(parent_matrix)
            except ValueError:
                return own
            return sx.compose(inverse, sx.compose(matrix,
                                                   sx.compose(parent_matrix,
                                                              initial[element])))

        copy_number = 0
        for kind, (elements, box) in enumerate(units):
            followers = linked_followers(elements)
            cells = list(range(kind, total, kinds))
            for cell in cells:
                origin = cell_origins[cell]
                if nest:
                    x, y, angle, width, height = origin
                    matrix = _placement_angle(box, mask_boxes[kind], x, y,
                                              angle, width, height)
                else:
                    x, y, turned = origin
                    matrix = _placement(box, x, y, turned)
                if cell == cells[0]:
                    for element in elements:
                        if id(element) in followers:
                            continue      # follows its owner / its path
                        element.set(PLACED_ATTR, str(initial[element]))
                        element.transform = placed_transform(element, matrix)
                    continue
                # copies get their own marker, so a later run still knows which
                # parts belong together (and never merges two copies)
                copy_number += 1
                mapping = {}
                pairs = []
                for element in elements:
                    duplicate = element.duplicate()
                    pairs.append((element, duplicate))
                    if element.get("id"):
                        mapping[element.get("id")] = duplicate
                    marker = element.get(STICKER_ATTR)
                    if marker:
                        duplicate.set(STICKER_ATTR, f"{marker}#{copy_number}")
                    if id(element) not in followers:
                        duplicate.set(PLACED_ATTR, str(initial[element]))
                        duplicate.transform = placed_transform(element, matrix)
                for _element, duplicate in pairs:
                    remap_references(duplicate, mapping)

        pages_before = len(self.svg.namedview.get_pages())
        self._trim_empty_pages(document_path)
        pages_after = len(self.svg.namedview.get_pages())
        self._write_run_log(pages_before, pages_after, len(units), total,
                            layout_kind)
        self._write_sheet_files(document_path, total)

    def _report_skipped(self, in_mark, unmeasured, document_path):
        if not in_mark and not unmeasured:
            return
        parts = []
        if in_mark:
            parts.append(f"{len(in_mark)} in the Mark layer")
        if unmeasured:
            parts.append(f"{len(unmeasured)} with no measurable size")
        names = ", ".join(sorted({
            f"{element.tag_name} {element.get('id') or '?'}"
            for element, _reason in in_mark
        } | {
            f"{element.tag_name} {element.get('id') or '?'}"
            for element in unmeasured
        })[:5])
        inkex.errormsg(
            "Left in place, not placed on a page: " + "; ".join(parts)
            + (f" ({names})" if names else "")
            + ". See the sticker_sheet_skipped.txt file next to the document."
        )
        if not document_path:
            return
        lines = ["Skipped objects (not placed on a page)", ""]
        for element, reason in in_mark:
            lines.append(f"- {_describe(element)}: {reason}")
        for element in unmeasured:
            lines.append(f"- {_describe(element)}: no measurable size")
        try:
            target = Path(document_path).with_name(
                Path(document_path).stem + "_sticker_sheet_skipped.txt")
            target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _drawable_boxes(self, document_path):
        """Every visible drawable with its box, measured once.

        sx.element_bbox follows the composed transforms (inkex's own
        bounding_box() stops at the element), so a copy moved by a transform
        lands on the right page.
        """
        found = []
        for element in self.svg.iterdescendants():
            if isinstance(element, (Layer, Group)):
                continue
            if not isinstance(element, (ShapeElement, Image, Use, TextElement)):
                continue
            if sx.is_definition(element):
                continue
            try:
                if not element.is_visible():
                    continue
            except Exception:
                continue
            box = sx.element_bbox(element, document_path)
            if box is not None:
                found.append((element, box))
        return found

    def _write_run_log(self, pages_before, pages_after, units, total,
                       layout_kind="plain"):
        """Write a short report of the last run next to the extension."""
        lines = [
            "Sticker Sheet - last run",
            f"units: {units}   cells: {total}   layout: {layout_kind}",
            f"pages before trim: {pages_before}   after trim: {pages_after}",
            "",
        ]
        pages = self.svg.namedview.get_pages()
        drawables = self._drawable_boxes(sx.document_path(self))
        for index, page in enumerate(pages):
            left, top, width, height = sx.page_box(page, self.svg)
            right, bottom = left + width, top + height
            inside = [
                (element, box) for element, box in drawables
                if (box[2] > left and box[0] < right
                    and box[3] > top and box[1] < bottom)
            ]
            lines.append(
                f"page {index + 1} ({left:g},{top:g} "
                f"{width:g}x{height:g}): {len(inside)} visible objects")
            for element, box in inside[:5]:
                layer = element.getparent()
                label = "?"
                while layer is not None:
                    if isinstance(layer, Layer):
                        label = (layer.label or "?").strip()
                        break
                    layer = layer.getparent()
                lines.append(
                    f"    {element.tag_name} id={element.get('id')!r} "
                    f"layer={label!r} bbox=({box[0]:.1f},{box[1]:.1f},"
                    f"{box[2]:.1f},{box[3]:.1f})")
        try:
            (HERE / "sticker_tools_last_run.txt").write_text(
                "\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _trim_empty_pages(self, document_path):
        """Drop empty pages at the end of the document."""
        namedview = self.svg.namedview
        try:
            pages = list(namedview.findall("inkscape:page"))
        except Exception:
            return
        boxes = [box for _element, box in self._drawable_boxes(document_path)]
        while len(pages) > 1:
            page = pages[-1]
            left, top, width, height = sx.page_box(page, self.svg)
            right, bottom = left + width, top + height
            used = any(
                box[2] > left and box[0] < right
                and box[3] > top and box[1] < bottom
                for box in boxes)
            if used:
                return
            page.getparent().remove(page)
            pages.pop()

    def _page_rect(self, index):
        try:
            return sx.page_rect(self.svg, index)
        except Exception:
            return sx.get_page_rect(self.svg)

    def _write_sheet_files(self, document_path, total):
        if not self.options.save_files:
            return
        pages = self.svg.namedview.get_pages()
        rects = []
        for index in range(len(pages)):
            rects.append(sx.page_rect(self.svg, index))
        try:
            written = sx.write_sheet_files(self.svg, document_path, rects)
        except OSError as exc:
            inkex.errormsg(f"Could not write the per-page files: {exc}")
            return
        if written and not document_path:
            folder = written[0].parent
            inkex.errormsg(
                "The document is not saved yet, so the per-page files were "
                f"written to {folder}")


if __name__ == "__main__":
    StickerSheet().run()
