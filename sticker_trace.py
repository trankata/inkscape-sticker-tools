#!/usr/bin/env python3
"""Trace the alpha outline of selected transparent images into a Cut layer."""
import base64
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import inkex
import numpy as np
from PIL import Image
from scipy import ndimage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "vendor"))
from svgelements import Matrix, Path as SvgPath


def _href(image):
    href = image.get("{http://www.w3.org/1999/xlink}href") or image.get("href")
    if not href:
        return None
    return href


def _load_image(image, document_path):
    href = _href(image)
    if not href:
        raise inkex.AbortExtension("Image has no href")
    if href.startswith("data:"):
        try:
            b64 = href.split(",", 1)[1]
            import io
            return Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGBA")
        except Exception as e:
            raise inkex.AbortExtension(f"Cannot read embedded image: {e}")
    path = Path(href)
    if not path.is_absolute():
        path = Path(document_path).parent / path
    if not path.exists():
        raise inkex.AbortExtension(f"Image not found: {path}")
    return Image.open(path).convert("RGBA")


def _potrace_path(mask, tmpdir):
    """Return an svgelements Path in mask pixel coordinates."""
    exe = shutil.which("potrace")
    if not exe:
        raise inkex.AbortExtension("potrace is not installed")
    # potrace reads 1-bit BMP: black is the foreground.
    bmp = tmpdir / "mask.bmp"
    out = tmpdir / "mask.svg"
    Image.fromarray(np.where(mask, 0, 255).astype("uint8")).convert("1").save(bmp)
    r = subprocess.run(
        [exe, "-s", "-o", str(out), "--flat", "--turdsize", "2", str(bmp)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if r.returncode != 0 or not out.exists():
        raise inkex.AbortExtension("potrace failed: " + r.stderr.decode(errors="replace")[:500])
    text = out.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'<g[^>]*transform="([^"]+)"', text)
    d = re.search(r'<path[^>]*\sd="([^"]+)"', text)
    if not d:
        raise inkex.AbortExtension("potrace returned no path")
    p = SvgPath(d.group(1))
    if m:
        tr = m.group(1)
        t = re.search(r"translate\(([-\d.]+)[ ,]+([-\d.]+)\)", tr)
        s = re.search(r"scale\(([-\d.]+)[ ,]+([-\d.]+)\)", tr)
        if t and s:
            tx, ty = float(t.group(1)), float(t.group(2))
            sx, sy = float(s.group(1)), float(s.group(2))
            p *= Matrix(sx, 0, 0, sy, tx, ty)
    return p


def trace_one(image, document_path, threshold=128):
    im = _load_image(image, document_path)
    alpha = np.array(im.getchannel("A"))
    mask = alpha >= max(1, min(255, int(threshold)))
    if not mask.any():
        raise inkex.AbortExtension("Image is fully transparent")
    # A sticker cut line is the outer silhouette; fill internal transparent holes.
    mask = ndimage.binary_fill_holes(mask)
    ys, xs = np.nonzero(mask)
    x0, y0 = int(xs.min()), int(ys.min())
    x1, y1 = int(xs.max()) + 1, int(ys.max()) + 1
    cropped = mask[y0:y1, x0:x1]
    with tempfile.TemporaryDirectory(prefix="sticker-trace-") as td:
        p = _potrace_path(cropped, Path(td))
    bb = image.bounding_box()
    if bb.width <= 0 or bb.height <= 0:
        raise inkex.AbortExtension("Image has no size")
    # Reject rotated images for now: an axis-aligned bbox would not follow them.
    tr = image.composed_transform()
    if abs(tr.b) > 1e-6 or abs(tr.c) > 1e-6:
        raise inkex.AbortExtension("Rotated images are not supported yet")
    # potrace coordinates are in cropped-mask pixels; map them to the SVG image box.
    sx = bb.width / float(im.width)
    sy = bb.height / float(im.height)
    ox = bb.left + x0 * sx
    oy = bb.top + y0 * sy
    p *= Matrix(sx, 0, 0, sy, ox, oy)
    return p


def _cut_layer(svg):
    for child in svg:
        if isinstance(child, inkex.Layer) and (child.label or "").strip() == "Cut":
            return child
    layer = inkex.Layer.new("Cut")
    svg.append(layer)
    return layer


class StickerTrace(inkex.EffectExtension):
    def add_arguments(self, pars):
        pars.add_argument("--threshold", type=int, default=128)

    def effect(self):
        images = list(self.svg.selection.filter(inkex.Image).values())
        if not images:
            raise inkex.AbortExtension("Select one or more transparent images")
        layer = _cut_layer(self.svg)
        for image in images:
            p = trace_one(image, self.document_path, self.options.threshold)
            el = inkex.PathElement()
            el.set("d", p.d())
            el.set("style", "fill:none;stroke:#ff0000;stroke-width:0.1;stroke-linejoin:round")
            layer.append(el)


if __name__ == "__main__":
    StickerTrace().run()
