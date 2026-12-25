#!/usr/bin/env python3
"""Headless end-to-end tests for the Inkscape extensions.

Skipped when Inkscape's inkex module cannot be imported.
"""

import base64
import io
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INKEX_DIR = Path("/usr/share/inkscape/extensions")
sys.path.insert(0, str(ROOT))


def _bootstrap_inkex():
    try:
        import inkex  # noqa: F401
        return True
    except ImportError:
        if not INKEX_DIR.exists():
            return False
        sys.path.insert(0, str(INKEX_DIR))
        try:
            import inkex  # noqa: F401
            return True
        except ImportError:
            return False


HAVE_INKEX = _bootstrap_inkex()
if HAVE_INKEX:
    import inkex
    import numpy as np
    from PIL import Image, ImageDraw
    import sticker_core as core
    import sticker_inkex as sx

PAGE = (
    '<svg xmlns="http://www.w3.org/2000/svg" '
    'xmlns:xlink="http://www.w3.org/1999/xlink" '
    'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
    'width="210mm" height="297mm" viewBox="0 0 210 297">'
)


def svg_document(body):
    return PAGE + body + "</svg>"


def write_blob(path, size=(200, 200)):
    alpha = Image.new("L", size, 0)
    draw = ImageDraw.Draw(alpha)
    side = min(size)
    draw.ellipse([side * 0.1, side * 0.1, side * 0.7, side * 0.7], fill=255)
    draw.ellipse([side * 0.3, side * 0.3, side * 0.5, side * 0.5], fill=0)
    draw.ellipse([side * 0.78, side * 0.78, side * 0.9, side * 0.9], fill=255)
    rgba = Image.new("RGBA", size, (30, 120, 220, 0))
    rgba.putalpha(alpha)
    rgba.save(path)


def write_photo(path, size=(200, 200)):
    """An opaque picture: white paper with a dark design in the middle."""
    image = Image.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle([size[0] * 0.25, size[1] * 0.2,
                    size[0] * 0.75, size[1] * 0.6], fill=(40, 90, 160))
    image.save(path, "JPEG", quality=95)


class ExtensionFilesCase(unittest.TestCase):
    """The .inx files must be loadable by Inkscape or it ignores them."""

    def test_inx_files_are_valid(self):
        from lxml import etree
        files = sorted(ROOT.glob("*.inx"))
        self.assertGreaterEqual(len(files), 3)
        for path in files:
            root = etree.parse(str(path)).getroot()
            self.assertEqual(
                root.tag, "{http://www.inkscape.org/namespace/inkscape/extension}"
                            "inkscape-extension", path.name)
            def child_text(parent, name):
                for child in parent:
                    if etree.QName(child).localname == name:
                        return (child.text or "").strip()
                return ""

            self.assertTrue(child_text(root, "name"), path.name)
            self.assertTrue(child_text(root, "id"), path.name)
            script = None
            for child in root:
                if etree.QName(child).localname == "script":
                    script = child
            self.assertIsNotNone(script, path.name)
            command = child_text(script, "command")
            self.assertTrue(command, path.name)
            self.assertTrue((ROOT / command.strip()).exists(),
                            f"{path.name}: missing script {command}")


@unittest.skipUnless(HAVE_INKEX, "Inkscape's inkex is not available")
class ExtensionCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sticker-test-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        write_blob(self.tmp / "blob.png")

    def run_extension(self, script, args, svg_text, document=True,
                      extra_env=None):
        env = dict(os.environ)
        if extra_env:
            env.update(extra_env)
        env["PYTHONPATH"] = os.pathsep.join(
            [str(INKEX_DIR)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
        )
        if document:
            env["DOCUMENT_PATH"] = str(self.tmp / "doc.svg")
        return __import__("subprocess").run(
            [sys.executable, str(ROOT / script), *args],
            input=svg_text.encode("utf-8"),
            capture_output=True,
            cwd=str(self.tmp),
            env=env,
        )

    def load(self, result):
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        return inkex.load_svg(io.StringIO(result.stdout.decode("utf-8"))).getroot()

    def cut_paths(self, svg):
        layer = sx.find_layer(svg, "Cut")
        self.assertIsNotNone(layer, "no Cut layer in the output")
        return layer.xpath(".//svg:path")

    def bbox(self, element):
        return sx.element_bbox(element, str(self.tmp / "doc.svg"))

    # --- tracing -------------------------------------------------------

    def ink_bbox(self, x, y, placed_w, placed_h):
        """Where the opaque ink of blob.png lands in document units."""
        with Image.open(self.tmp / "blob.png") as im:
            mask = core.fill_internal_holes(core.alpha_mask(im, 128))
            scale_x = placed_w / im.width
            scale_y = placed_h / im.height
        ys, xs = mask.nonzero()
        return (
            x + xs.min() * scale_x,
            y + ys.min() * scale_y,
            x + (xs.max() + 1) * scale_x,
            y + (ys.max() + 1) * scale_y,
        )

    def test_trace_full_cut_adds_a_red_line(self):
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="100" height="100" '
            'xlink:href="blob.png"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_trace.py",
                ["--id=img1", "--cut=true", "--cut_offset=1", "--bg=true",
                 "--bg_offset=3", "--full_cut=true"],
                svg,
            )
        )
        strokes = [(p.get("style") or "") for p in out.xpath(".//svg:path")
                   if "stroke:#" in (p.get("style") or "")]
        self.assertEqual(len(strokes), 2)
        self.assertTrue(any("stroke:#00ff00" in st for st in strokes),
                        "the cut contour is not green")
        self.assertTrue(any("stroke:#ff0000" in st for st in strokes),
                        "the full cut is not red")
        red = [p for p in out.xpath(".//svg:path")
               if "stroke:#ff0000" in (p.get("style") or "")][0]
        white = [p for p in out.xpath(".//svg:path")
                 if "fill:#ffffff" in (p.get("style") or "")][0]
        red_box = self.bbox(red)
        white_box = self.bbox(white)
        # the red line is half a millimetre inside the printed background
        self.assertAlmostEqual(red_box[0], white_box[0] + 0.5, delta=0.15)
        self.assertAlmostEqual(red_box[1], white_box[1] + 0.5, delta=0.15)
        self.assertAlmostEqual(red_box[2], white_box[2] - 0.5, delta=0.15)
        self.assertAlmostEqual(red_box[3], white_box[3] - 0.5, delta=0.15)

    def test_trace_full_cut_groups_the_cut_layer_by_colour(self):
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="100" height="100" '
            'xlink:href="blob.png"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_trace.py",
                ["--id=img1", "--cut=true", "--cut_offset=1", "--bg=true",
                 "--bg_offset=3", "--full_cut=true"],
                svg,
            )
        )
        cut = [g for g in out.xpath(".//svg:g")
               if g.get("{http://www.inkscape.org/namespaces/inkscape}label")
               == "Cut"][0]
        groups = [g for g in cut if g.tag_name == "g"]
        self.assertEqual(len(groups), 2)
        colours = []
        for g in groups:
            strokes = {("green" if "stroke:#00ff00" in (p.get("style") or "")
                        else "red") for p in g if p.tag_name == "path"}
            self.assertEqual(len(strokes), 1, "a group mixes both colours")
            colours.append(strokes.pop())
        self.assertEqual(sorted(colours), ["green", "red"])
        # each group holds exactly its colour
        for g in groups:
            for p in g:
                if p.tag_name == "path":
                    style = p.get("style") or ""
                    self.assertIn("stroke:#00ff00" if "green" in colours[
                        groups.index(g)] else "stroke:#ff0000", style)

    def test_big_picture_is_a_file_in_the_render_copy(self):
        # a data URI over 10 MB cannot be read back by libxml2 (code 77), so
        # the render copy references pictures by file name instead
        import sticker_trace
        payload = b"x" * 64
        data = "data:image/png;base64," + base64.b64encode(payload).decode()
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            f'<image id="img1" x="20" y="30" width="40" height="40" '
            f'xlink:href="{data}"/></g>'
        )
        root = inkex.load_svg(io.BytesIO(svg.encode())).getroot()
        folder = Path(self.tmp) / "render"
        folder.mkdir()
        sticker_trace._embed_images(root, None, folder)
        image = root.xpath(".//svg:image")[0]
        self.assertEqual(image.get("{http://www.w3.org/1999/xlink}href"),
                         "image1.png")
        self.assertEqual((folder / "image1.png").read_bytes(), payload)

    def test_trace_creates_red_contour_in_cut_layer(self):
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="100" height="100" '
            'xlink:href="blob.png"/></g>'
        )
        out = self.load(
            self.run_extension("sticker_trace.py", ["--id=img1", "--cut_offset=0"], svg)
        )
        self.assertIsNone(out.xpath(".//svg:image")[0].get("clip-path"))
        paths = self.cut_paths(out)
        self.assertEqual(len(paths), 1)
        self.assertIn("stroke:#ff0000", paths[0].get("style"))
        left, top, right, bottom = self.bbox(paths[0])
        expected = self.ink_bbox(20.0, 30.0, 100.0, 100.0)
        self.assertAlmostEqual(left, expected[0], delta=0.6)
        self.assertAlmostEqual(top, expected[1], delta=0.6)
        self.assertAlmostEqual(right, expected[2], delta=0.6)
        self.assertAlmostEqual(bottom, expected[3], delta=0.6)

    def test_cut_offset_grows_the_contour(self):
        svg = svg_document(
            '<image id="img1" x="20" y="30" width="100" height="100" '
            'xlink:href="blob.png"/>'
        )
        out = self.load(
            self.run_extension(
                "sticker_trace.py", ["--id=img1", "--cut_offset=3"], svg
            )
        )
        left, top, right, bottom = self.bbox(self.cut_paths(out)[0])
        expected = self.ink_bbox(20.0, 30.0, 100.0, 100.0)
        self.assertAlmostEqual(left, expected[0] - 3.0, delta=0.6)
        self.assertAlmostEqual(top, expected[1] - 3.0, delta=0.6)
        self.assertAlmostEqual(right, expected[2] + 3.0, delta=0.6)
        self.assertAlmostEqual(bottom, expected[3] + 3.0, delta=0.6)

    def test_trace_follows_a_rotated_image(self):
        # A square is centrally symmetric, so its bounding box keeps the same
        # centre under rotation and grows by cos + sin of the angle.
        square = Image.new("L", (200, 200), 0)
        ImageDraw.Draw(square).rectangle([20, 20, 179, 179], fill=255)
        rgba = Image.new("RGBA", (200, 200), (30, 120, 220, 0))
        rgba.putalpha(square)
        rgba.save(self.tmp / "square.png")
        svg = svg_document(
            '<image id="img1" x="20" y="30" width="100" height="100" '
            'xlink:href="square.png" transform="rotate(20 70 80)"/>'
        )
        out = self.load(
            self.run_extension("sticker_trace.py", ["--id=img1", "--cut_offset=0"], svg)
        )
        left, top, right, bottom = self.bbox(self.cut_paths(out)[0])
        self.assertAlmostEqual((left + right) / 2.0, 70.0, delta=0.6)
        self.assertAlmostEqual((top + bottom) / 2.0, 80.0, delta=0.6)
        rotated = 80.0 * (math.cos(math.radians(20)) + math.sin(math.radians(20)))
        self.assertAlmostEqual(right - left, rotated, delta=0.8)

    def test_trace_refuses_a_fully_transparent_image(self):
        Image.new("RGBA", (20, 20), (0, 0, 0, 0)).save(self.tmp / "empty.png")
        svg = svg_document(
            '<image id="img1" x="0" y="0" width="10" height="10" '
            'xlink:href="empty.png"/>'
        )
        result = self.run_extension(
            "sticker_trace.py", ["--id=img1", "--cut_offset=0"], svg
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("transparent", result.stderr.decode("utf-8", "replace"))

    def test_trace_printed_background_sits_under_the_image(self):
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="100" height="100" '
            'xlink:href="blob.png"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_trace.py",
                ["--id=img1", "--cut_offset=1", "--bg=true",
                 "--bg_offset=5", "--bg_color=4294967295"],
                svg,
            )
        )
        children = list(sx.find_layer(out, "Art"))
        self.assertEqual([child.tag_name for child in children], ["path", "image"])
        background = children[0]
        self.assertIn("#ffffff", background.get("style"))
        self.assertIn("stroke:none", background.get("style"))
        left, top, right, bottom = self.bbox(background)
        expected = self.ink_bbox(20.0, 30.0, 100.0, 100.0)
        self.assertAlmostEqual(left, expected[0] - 5.0, delta=0.6)
        self.assertAlmostEqual(top, expected[1] - 5.0, delta=0.6)
        self.assertAlmostEqual(right, expected[2] + 5.0, delta=0.6)
        self.assertAlmostEqual(bottom, expected[3] + 5.0, delta=0.6)
        self.assertEqual(len(self.cut_paths(out)), 1)

    def test_trace_can_skip_the_cut_contour(self):
        svg = svg_document(
            '<image id="img1" x="20" y="30" width="100" height="100" '
            'xlink:href="blob.png"/>'
        )
        out = self.load(
            self.run_extension(
                "sticker_trace.py",
                ["--id=img1", "--cut=false", "--bg=true", "--bg_offset=2"],
                svg,
            )
        )
        self.assertIsNone(sx.find_layer(out, "Cut"))
        self.assertEqual(len(out.xpath(".//svg:path")), 1)

    def test_trace_removes_a_white_background(self):
        art = Image.new("RGB", (200, 200), "white")
        ImageDraw.Draw(art).ellipse([40, 40, 159, 159], fill=(200, 60, 60))
        art.save(self.tmp / "white_bg.png")
        svg = svg_document(
            '<image id="img1" x="20" y="30" width="100" height="100" '
            'xlink:href="white_bg.png"/>'
        )
        out = self.load(
            self.run_extension("sticker_trace.py", ["--id=img1", "--cut_offset=0"], svg)
        )
        left, top, right, bottom = self.bbox(self.cut_paths(out)[0])
        self.assertAlmostEqual(left, 40.0, delta=1.0)
        self.assertAlmostEqual(top, 50.0, delta=1.0)
        self.assertAlmostEqual(right, 100.0, delta=1.0)
        self.assertAlmostEqual(bottom, 110.0, delta=1.0)

        # the opaque background is clipped away from the printed picture
        image = out.xpath(".//svg:image")[0]
        clip_ref = image.get("clip-path")
        self.assertTrue(clip_ref and clip_ref.startswith("url(#"), clip_ref)
        clip = out.getElementById(clip_ref[5:-1])
        self.assertIsNotNone(clip, "missing clipPath")
        clip_path = clip[0]
        probe = inkex.PathElement()
        probe.set("d", str(clip_path.path.transform(image.composed_transform())))
        out.append(probe)
        probe_box = self.bbox(probe)
        probe.getparent().remove(probe)
        self.assertAlmostEqual(probe_box[0], 40.0, delta=1.0)
        self.assertAlmostEqual(probe_box[2], 100.0, delta=1.0)

    def test_trace_splits_a_sheet_of_stickers(self):
        sheet = Image.new("RGB", (400, 200), "white")
        draw = ImageDraw.Draw(sheet)
        draw.ellipse([20, 20, 120, 120], fill=(220, 80, 40))
        draw.rectangle([160, 40, 250, 150], fill=(40, 120, 200))
        draw.ellipse([290, 50, 380, 140], fill=(60, 170, 90))
        sheet.save(self.tmp / "sheet.jpg", quality=88)
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="80" height="40" '
            'xlink:href="sheet.jpg"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_trace.py",
                ["--id=img1", "--separate=true", "--cut_offset=1",
                 "--bg=true", "--bg_offset=2", "--bg_color=#ffd54a"],
                svg,
            )
        )
        self.assertEqual(len(out.xpath(".//svg:image")), 3)
        self.assertEqual(len(self.cut_paths(out)), 3)
        backgrounds = [
            path for path in out.xpath(".//svg:path")
            if "fill:#ffd54a" in (path.get("style") or "")
        ]
        self.assertEqual(len(backgrounds), 3)
        boxes = sorted(self.bbox(image) for image in out.xpath(".//svg:image"))
        # three shapes side by side: 100 px, 90 px and 90 px wide at 0.2 mm/px,
        # with a pixel of tracing slack on every side
        widths = [box[2] - box[0] for box in boxes]
        for width, expected in zip(widths, (20.0, 18.0, 18.0)):
            self.assertAlmostEqual(width, expected, delta=1.5)
        self.assertLess(boxes[0][2], boxes[1][0])   # still in the right order

    def test_trace_removes_the_shadow_under_the_art(self):
        art = Image.new("RGB", (200, 200), "white")
        draw = ImageDraw.Draw(art)
        draw.ellipse([20, 20, 180, 180], fill=(222, 222, 222))   # shadow
        draw.ellipse([60, 60, 140, 140], fill=(230, 90, 40))     # artwork
        art.save(self.tmp / "shadow.jpg", quality=90)
        svg = svg_document(
            '<image id="img1" x="20" y="30" width="100" height="100" '
            'xlink:href="shadow.jpg"/>'
        )
        plain = self.load(self.run_extension(
            "sticker_trace.py", ["--id=img1", "--cut_offset=0"], svg))
        removed = self.load(self.run_extension(
            "sticker_trace.py", ["--id=img1", "--cut_offset=0", "--shadow=60"], svg))
        plain_box = self.bbox(self.cut_paths(plain)[0])
        removed_box = self.bbox(self.cut_paths(removed)[0])
        # 20..180 px of 200 px over 100 mm = 10 mm of shadow around the art
        self.assertAlmostEqual(plain_box[2] - plain_box[0], 80.0, delta=1.5)
        self.assertAlmostEqual(removed_box[2] - removed_box[0], 40.0, delta=1.5)

    def test_trace_needs_at_least_one_offset(self):
        svg = svg_document(
            '<image id="img1" x="20" y="30" width="10" height="10" '
            'xlink:href="blob.png"/>'
        )
        result = self.run_extension(
            "sticker_trace.py", ["--id=img1", "--cut=false"], svg
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Nothing to draw", result.stderr.decode("utf-8", "replace"))

    # --- sheet builder -------------------------------------------------

    def sheet_document(self):
        return svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000;stroke-width:0.25"/></g>'
        )

    def test_sheet_repeats_artwork_and_cut_contours(self):
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=6", "--columns=3",
                 "--gap_x=4", "--gap_y=4", "--margin=10"],
                self.sheet_document(),
            )
        )
        self.assertEqual(len(out.xpath(".//svg:image")), 6)
        cuts = sorted(self.cut_paths(out), key=lambda el: (self.bbox(el)[1], self.bbox(el)[0]))
        self.assertEqual(len(cuts), 6)
        positions, _, _ = core.grid_layout(6, 40.0, 40.0, 190.0, 277.0,
                                           gap_x=4.0, gap_y=4.0, columns=3)
        for element, (px, py) in zip(cuts, positions):
            left, top, right, bottom = self.bbox(element)
            self.assertAlmostEqual(left, 10.0 + px, delta=1e-6)
            self.assertAlmostEqual(top, 10.0 + py, delta=1e-6)
            self.assertAlmostEqual(right - left, 40.0, delta=1e-6)

    def test_sheet_repeats_every_sticker_kind(self):
        square = Image.new("L", (200, 200), 0)
        ImageDraw.Draw(square).rectangle([20, 20, 179, 179], fill=255)
        rgba = Image.new("RGBA", (200, 200), (30, 120, 220, 0))
        rgba.putalpha(square)
        rgba.save(self.tmp / "square.png")
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/>'
            '<image id="img2" x="100" y="30" width="40" height="40" '
            'xlink:href="square.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/>'
            '<path id="cut2" d="M 100,30 L 140,30 L 140,70 L 100,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=img2", "--id=cut1", "--id=cut2",
                 "--copies=3", "--gap_x=4", "--gap_y=4", "--margin=10"],
                svg,
            )
        )
        self.assertEqual(len(out.xpath(".//svg:image")), 6)
        self.assertEqual(len(self.cut_paths(out)), 6)
        seen = {}
        for element in out.xpath(".//svg:image"):
            seen[element.get(sx.XLINK_HREF)] = seen.get(element.get(sx.XLINK_HREF), 0) + 1
        self.assertEqual(seen, {"blob.png": 3, "square.png": 3})
        places = sorted((round(self.bbox(el)[0], 3), round(self.bbox(el)[1], 3))
                        for el in self.cut_paths(out))
        self.assertEqual(places, [(19.0, 106.5), (19.0, 150.5), (63.0, 106.5),
                                  (63.0, 150.5), (107.0, 106.5), (151.0, 106.5)])

    def test_sheet_fills_following_pages_and_writes_cut_files(self):
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=30", "--gap_x=4",
                 "--gap_y=4", "--margin=10"],
                self.sheet_document(),
            )
        )
        self.assertEqual(len(out.namedview.get_pages()), 2)
        self.assertEqual(len(out.xpath(".//svg:image")), 30)
        folder = self.tmp / "doc_sheets"
        first = folder / "doc_sheet1.svg"
        second = folder / "doc_sheet2.svg"
        self.assertTrue(first.exists() and second.exists(), "per-page files missing")
        # pages are filled one after another: 24 fit, the last 6 go on page two
        # every page file stands on its own: page at the origin, same viewBox
        for path, count, view in ((first, 24, "0 0 210 297"),
                                  (second, 6, "0 0 210 297")):
            root = inkex.load_svg(io.BytesIO(path.read_bytes())).getroot()
            self.assertEqual(len(root.xpath(".//svg:image")), count, path.name)
            self.assertEqual(len(self.cut_paths(root)), count, path.name)
            self.assertEqual(root.get("viewBox"), view, path.name)

    def test_sheet_can_start_from_a_given_page(self):
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=2", "--gap_x=4",
                 "--gap_y=4", "--margin=10", "--page=2"],
                self.sheet_document(),
            )
        )
        self.assertEqual(len(out.namedview.get_pages()), 2)
        for element in out.xpath(".//svg:image"):
            left, top, right, bottom = self.bbox(element)
            self.assertGreater(left, 210.0)

    def test_sheet_keeps_touching_stickers_apart(self):
        # the two outlines touch: the traced markers must keep them separate
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/>'
            '<image id="img2" x="53" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g>'
        )
        traced = self.load(
            self.run_extension(
                "sticker_trace.py",
                ["--id=img1", "--id=img2", "--cut_offset=1"], svg))
        markers = {el.get("data-sticker") for el in traced.xpath(".//svg:image")}
        self.assertEqual(len(markers), 2)
        self.assertNotIn(None, markers)
        for index, path in enumerate(self.cut_paths(traced), start=1):
            path.set("id", f"cut{index}")
        out = self.load(self.run_extension(
            "sticker_sheet.py",
            ["--id=img1", "--id=img2", "--id=cut1", "--id=cut2",
             "--copies=1", "--gap_x=1", "--gap_y=1", "--margin=10"],
            traced.tostring().decode("utf-8")))
        cuts = sorted(self.cut_paths(out), key=lambda el: self.bbox(el)[0])
        self.assertEqual(len(cuts), 2)
        # separate stickers are placed with the requested gap
        self.assertAlmostEqual(self.bbox(cuts[1])[0] - self.bbox(cuts[0])[2],
                               1.0, delta=0.05)

    def test_sheet_spreads_many_copies_over_pages(self):
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=50", "--gap_x=4",
                 "--gap_y=4", "--margin=10"],
                self.sheet_document(),
            )
        )
        self.assertEqual(len(out.namedview.get_pages()), 3)   # 24 + 24 + 2
        self.assertEqual(len(out.xpath(".//svg:image")), 50)
        self.assertTrue((self.tmp / "doc_sheets" / "doc_sheet3.svg").exists())

    def test_sheet_keeps_exact_gaps_for_different_sizes(self):
        square = Image.new("L", (200, 200), 0)
        ImageDraw.Draw(square).rectangle([20, 20, 179, 179], fill=255)
        rgba = Image.new("RGBA", (200, 200), (30, 120, 220, 0))
        rgba.putalpha(square)
        rgba.save(self.tmp / "square.png")
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/>'
            '<image id="img2" x="120" y="30" width="25" height="25" '
            'xlink:href="square.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/>'
            '<path id="cut2" d="M 120,30 L 145,30 L 145,55 L 120,55 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=img2", "--id=cut1", "--id=cut2",
                 "--copies=2", "--columns=4",
                 "--gap_x=1", "--gap_y=1", "--margin=10"],
                svg,
            )
        )
        boxes = sorted((self.bbox(el) for el in self.cut_paths(out)),
                       key=lambda box: (round(box[1], 3), round(box[0], 3)))
        row = [box for box in boxes if abs(box[1] - boxes[0][1]) < 0.01]
        self.assertEqual(len(row), 4)
        for left, right in zip(row, row[1:]):
            self.assertAlmostEqual(right[0] - left[2], 1.0, delta=1e-6)

    def test_sheet_turns_a_sticker_that_only_fits_sideways(self):
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="0" y="0" width="210" height="20" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 0,0 L 210,0 L 210,20 L 0,20 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=1", "--gap_x=1",
                 "--gap_y=1", "--margin=4"],
                svg,
            )
        )
        left, top, right, bottom = self.bbox(self.cut_paths(out)[0])
        self.assertAlmostEqual(right - left, 20.0, delta=0.6)
        self.assertAlmostEqual(bottom - top, 210.0, delta=0.6)
        # centred inside the first page, not somewhere else
        self.assertAlmostEqual(left, 4.0 + (202.0 - 20.0) / 2.0, delta=0.6)
        self.assertAlmostEqual(top, 4.0 + (289.0 - 210.0) / 2.0, delta=0.6)

    def test_sheet_turns_a_far_away_sticker_inside_the_page(self):
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="300" y="590" width="210" height="20" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 300,590 L 510,590 L 510,610 L 300,610 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=1", "--gap_x=1",
                 "--gap_y=1", "--margin=4"],
                svg,
            )
        )
        left, top, right, bottom = self.bbox(self.cut_paths(out)[0])
        self.assertAlmostEqual(right - left, 20.0, delta=0.6)
        self.assertAlmostEqual(bottom - top, 210.0, delta=0.6)
        self.assertAlmostEqual(left, 4.0 + (202.0 - 20.0) / 2.0, delta=0.6)
        self.assertAlmostEqual(top, 4.0 + (289.0 - 210.0) / 2.0, delta=0.6)

    def test_sheet_files_are_written_for_an_unsaved_document(self):
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=30", "--gap_x=4",
                 "--gap_y=4", "--margin=10"],
                self.sheet_document(), document=False,
                extra_env={"HOME": str(self.tmp)},
            )
        )
        self.assertEqual(len(out.namedview.get_pages()), 2)
        folder = self.tmp / "untitled_sheets"
        self.assertTrue((folder / "untitled_sheet1.svg").exists(),
                        "per-page file missing for an unsaved document")
        self.assertTrue((folder / "untitled_sheet2.svg").exists())

    @unittest.skipUnless(shutil.which("inkscape")
                         or shutil.which("rsvg-convert"),
                         "needs inkscape or rsvg-convert")
    def test_trace_background_follows_a_group_transform(self):
        # the group is moved by translate(20, 30): the outline and the
        # background must land in document space, not be moved again
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Print">'
            '<g id="composition" transform="translate(20,30)">'
            '<rect id="r1" x="20" y="20" width="40" height="40" '
            'style="fill:#3366cc"/></g></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_trace.py",
                ["--id=composition", "--cut=true", "--cut_offset=1",
                 "--bg=true", "--bg_offset=2", "--bg_color=#ffffff"],
                svg,
            )
        )
        def placed(element):
            box = element.path.transform(
                element.composed_transform()).bounding_box()
            return (box.left, box.top, box.right, box.bottom)

        cut = placed(self.cut_paths(out)[0])
        for got, expected in zip(cut, (39.0, 49.0, 81.0, 91.0)):
            self.assertAlmostEqual(got, expected, delta=1.5)
        backgrounds = [el for el in out.xpath(".//svg:path")
                       if "fill:#ffffff"
                       in (el.get("style") or "").replace(" ", "")]
        self.assertEqual(len(backgrounds), 1)
        background = placed(backgrounds[0])
        for got, expected in zip(background, (38.0, 48.0, 82.0, 92.0)):
            self.assertAlmostEqual(got, expected, delta=1.5)

    @unittest.skipUnless(shutil.which("inkscape")
                         or shutil.which("rsvg-convert"),
                         "needs inkscape or rsvg-convert")
    def test_trace_ignores_a_shadow_filter(self):
        def document(style):
            return svg_document(
                '<defs><filter id="blur" x="-0.5" y="-0.5" width="2" '
                'height="2"><feGaussianBlur in="SourceGraphic" '
                'stdDeviation="5"/></filter></defs>'
                '<g inkscape:groupmode="layer" inkscape:label="Print">'
                f'<g id="composition" style="{style}">'
                '<rect id="r1" x="40" y="40" width="80" height="60" '
                'style="fill:#3366cc"/></g></g>'
            )
        plain = self.load(self.run_extension(
            "sticker_trace.py",
            ["--id=composition", "--cut=true", "--cut_offset=1",
             "--bg=true", "--bg_offset=2", "--bg_color=#ffffff"],
            document("display:inline")))
        shadowed = self.load(self.run_extension(
            "sticker_trace.py",
            ["--id=composition", "--cut=true", "--cut_offset=1",
             "--bg=true", "--bg_offset=2", "--bg_color=#ffffff"],
            document("display:inline;filter:url(#blur)")))
        plain_box = self.bbox(self.cut_paths(plain)[0])
        shadow_box = self.bbox(self.cut_paths(shadowed)[0])
        for got, expected in zip(shadow_box, plain_box):
            self.assertAlmostEqual(got, expected, delta=1.0)
        background = [el for el in shadowed.xpath(".//svg:path")
                      if "fill:#ffffff" in (el.get("style") or "")][0]
        self.assertIn("filter:none", background.get("style"))
        self.assertIn("filter:none", self.cut_paths(shadowed)[0].get("style"))

    @unittest.skipUnless(shutil.which("inkscape")
                         or shutil.which("rsvg-convert"),
                         "needs inkscape or rsvg-convert")
    def test_trace_clips_shadows_to_the_artwork(self):
        svg = svg_document(
            '<defs><filter id="f1">'
            '<feGaussianBlur stdDeviation="3"/></filter></defs>'
            '<g inkscape:groupmode="layer" inkscape:label="Print">'
            '<g id="composition" style="filter:url(#f1)">'
            '<rect id="r1" x="40" y="40" width="80" height="60" '
            'style="fill:#3366cc"/></g></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_trace.py",
                ["--id=composition", "--cut=true", "--cut_offset=1",
                 "--bg=true", "--bg_offset=2", "--bg_color=#ffffff"],
                svg,
            )
        )
        filtered = [g for g in out.xpath(".//svg:g")
                    if "filter:url(#f1)" in (g.get("style") or "")]
        self.assertEqual(len(filtered), 1)
        self.assertTrue(filtered[0].get("clip-path"),
                        "the shadow was not clipped to the artwork")
        # an id-less path in <clipPath> makes Inkscape move a label laid out
        # on a textPath (and the offset outline that follows it)
        for clip in out.xpath(".//svg:clipPath"):
            for shape in clip:
                self.assertTrue(shape.get("id"), "clip shape without an id")
        backgrounds = [el for el in out.xpath(".//svg:path")
                       if "fill:#ffffff"
                       in (el.get("style") or "").replace(" ", "")]
        self.assertEqual(len(backgrounds), 1)
        node = backgrounds[0].getparent()
        while node is not None:
            self.assertNotIn("filter:url(#f1)", node.get("style") or "",
                             "the background sits inside the shadowed group")
            node = node.getparent()

    @unittest.skipUnless(shutil.which("inkscape")
                         or shutil.which("rsvg-convert"),
                         "needs inkscape or rsvg-convert")
    def test_trace_sees_text_inside_tspans(self):
        # the text sits far below the square; if its tspan were hidden the
        # outline would stop at the square
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Print">'
            '<g id="composition">'
            '<rect id="r1" x="40" y="40" width="80" height="60" '
            'style="fill:#3366cc"/>'
            '<text id="t1" x="50" y="200" style="font-size:14px">'
            '<tspan id="ts1" x="50" y="200">HELLO</tspan></text></g></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_trace.py",
                ["--id=composition", "--cut=true", "--cut_offset=1",
                 "--bg=false"],
                svg,
            )
        )
        cuts = self.cut_paths(out)
        self.assertEqual(len(cuts), 1)
        self.assertGreater(self.bbox(cuts[0])[3], 195.0,
                           "the text in its tspan was left out of the outline")

    @unittest.skipUnless(shutil.which("inkscape")
                         or shutil.which("rsvg-convert"),
                         "needs inkscape or rsvg-convert")
    def test_trace_outlines_a_mixed_group(self):
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Print">'
            '<g id="composition">'
            '<circle id="ring" cx="60" cy="70" r="30" style="fill:#3366cc"/>'
            '<image id="img1" x="100" y="40" width="40" height="40" '
            'xlink:href="blob.png"/></g></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_trace.py",
                ["--id=composition", "--cut=true", "--cut_offset=1",
                 "--bg=true", "--bg_offset=3", "--bg_color=#ffffff"],
                svg,
            )
        )
        cuts = self.cut_paths(out)
        self.assertEqual(len(cuts), 1)
        cut = self.bbox(cuts[0])
        ink = self.ink_bbox(100.0, 40.0, 40.0, 40.0)
        self.assertAlmostEqual(cut[0], min(30.0, ink[0]) - 1.0, delta=1.5)
        self.assertAlmostEqual(cut[1], min(40.0, ink[1]) - 1.0, delta=1.5)
        self.assertAlmostEqual(cut[2], max(90.0, ink[2]) + 1.0, delta=1.5)
        self.assertAlmostEqual(cut[3], max(100.0, ink[3]) + 1.0, delta=1.5)
        backgrounds = [el for el in out.xpath(".//svg:path")
                       if "fill:#ffffff"
                       in (el.get("style") or "").replace(" ", "")]
        self.assertEqual(len(backgrounds), 1)
        # the printed background sits under the artwork
        parent = backgrounds[0].getparent()
        ring = out.xpath("//*[@id='ring']")[0]
        self.assertLess(list(parent).index(backgrounds[0]),
                        list(parent).index(ring))
        background = self.bbox(backgrounds[0])
        for got, expected in zip(background,
                                 (cut[0] - 2.0, cut[1] - 2.0,
                                  cut[2] + 2.0, cut[3] + 2.0)):
            self.assertAlmostEqual(got, expected, delta=1.0)
        markers = {el.get("data-sticker") for el in out.iterdescendants()
                   if el.get("data-sticker")}
        self.assertEqual(len(markers), 1)
        self.assertIsNotNone(cuts[0].get("data-sticker"))

    def test_sheet_places_a_sticker_inside_a_scaled_group(self):
        # a composition scaled down by its group: boxes and placement must use
        # document space, not the group's own units
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<g id="scaled" transform="scale(0.5)">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<g id="scaledcut" transform="scale(0.5)">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=2", "--gap_x=1",
                 "--gap_y=1", "--margin=4"],
                svg,
            )
        )
        cuts = sorted(self.cut_paths(out), key=lambda el: self.bbox(el)[0])
        self.assertEqual(len(cuts), 2)
        for path in cuts:
            box = self.bbox(path)
            self.assertAlmostEqual(box[2] - box[0], 20.0, delta=1.5)
            self.assertAlmostEqual(box[3] - box[1], 20.0, delta=1.5)
        self.assertAlmostEqual(self.bbox(cuts[1])[0] - self.bbox(cuts[0])[2],
                               1.0, delta=0.2)

    def test_sheet_ignores_tspans(self):
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<text id="t1" x="50" y="100" style="font-size:20px">'
            '<tspan id="ts1" x="50" y="100">HELLO</tspan></text>'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g>'
        )
        import sticker_sheet
        root = inkex.load_svg(io.BytesIO(svg.encode())).getroot()
        sources, _ = sticker_sheet.document_sources(root)
        self.assertEqual([el.get("id") for el in sources], ["t1", "img1"])

    def test_sheet_files_are_copied_not_reparsed(self):
        # a picture embedded in the document can make it tens of megabytes;
        # a re-parse would hit libxml2's limit, so pages must be deep copies
        from unittest import mock
        svg = svg_document(
            '<sodipodi:namedview id="nv" xmlns:sodipodi='
            '"http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd">'
            '<inkscape:page x="0" y="0" width="210" height="297"/>'
            '<inkscape:page x="210" y="0" width="210" height="297"/>'
            '</sodipodi:namedview>'
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/>'
            '<image id="img2" x="260" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/>'
            '<path id="cut2" d="M 260,30 L 300,30 L 300,70 L 260,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        root = inkex.load_svg(io.BytesIO(svg.encode())).getroot()
        with mock.patch("lxml.etree.fromstring",
                        side_effect=AssertionError("document re-parsed")):
            written = sx.write_sheet_files(
                root, str(self.tmp / "doc.svg"),
                [(0.0, 0.0, 210.0, 297.0), (210.0, 0.0, 210.0, 297.0)])
        self.assertEqual(len(written), 2)
        self.assertTrue(written[0].exists() and written[1].exists())

    def test_sheet_removes_a_stale_contour(self):
        # an old contour (no marker) sits on a sticker whose own cut is marked
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" data-sticker="s1" x="20" y="30" width="40" '
            'height="40" xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" data-sticker="s1" '
            'd="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/>'
            '<path id="oldcut" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--all_objects=true", "--copies=2", "--gap_x=4",
                 "--gap_y=4", "--margin=10"],
                svg,
            )
        )
        self.assertEqual(len(out.xpath(".//svg:image")), 2)
        self.assertEqual(len(self.cut_paths(out)), 2)

    def test_sheet_returns_a_contour_with_a_different_marker(self):
        # the contour sits on the sticker but carries another marker (or none):
        # the sticker has no cut of its own, so the contour is given back to it
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" data-sticker="s1" x="20" y="30" width="40" '
            'height="40" xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--all_objects=true", "--copies=2", "--gap_x=4",
                 "--gap_y=4", "--margin=10"],
                svg,
            )
        )
        self.assertEqual(len(out.xpath(".//svg:image")), 2)
        self.assertEqual(len(self.cut_paths(out)), 2)

    def test_sheet_expands_selected_groups(self):
        # the selection hands over groups, not their parts: the sticker must
        # still be one unit (the marker is on the leaves)
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<g id="g1">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<g id="g2">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=g1", "--id=g2", "--copies=2", "--gap_x=4",
                 "--gap_y=4", "--margin=10"],
                svg,
            )
        )
        self.assertEqual(len(out.xpath(".//svg:image")), 2)
        self.assertEqual(len(self.cut_paths(out)), 2)

    def test_sheet_keeps_linked_text_with_its_path(self):
        # text on a textPath and a linked offset follow their own parts:
        # moving them too doubles the move, and a copy must point at the copy
        body = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<path id="curve" data-sticker="s1" '
            'd="M 10 100 C 40 80 70 120 100 100" '
            'style="fill:none;stroke:#000000"/>'
            '<text id="label" data-sticker="s1" transform="translate(20,80)" '
            'style="font-size:10px"><textPath xlink:href="#curve">HI</textPath>'
            '</text>'
            '<path id="outline" data-sticker="s1" xlink:href="#label" '
            'd="M 10 100 L 20 100" style="fill:none;stroke:#000000"/>'
            '</g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" data-sticker="s1" '
            'd="M 5,70 L 105,70 L 105,105 L 5,105 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(self.run_extension(
            "sticker_sheet.py",
            ["--id=curve", "--id=label", "--id=outline", "--id=cut1",
             "--copies=2", "--gap_x=2", "--gap_y=2", "--margin=5"], body))
        curves = [p for p in out.xpath(".//svg:path")
                  if "M 10 100 C 40 80 70 120 100 100" in (p.get("d") or "")]
        self.assertEqual(len(curves), 2)
        # the original curve stayed put (the text's transform carries the move)
        self.assertIn(curves[0].get("transform") or "", ("", None))
        texts = out.xpath(".//svg:text")
        self.assertEqual(len(texts), 2)
        targets = [t.find("{http://www.w3.org/2000/svg}textPath").get(
            "{http://www.w3.org/1999/xlink}href") for t in texts]
        self.assertNotEqual(targets[0], targets[1],
                            "the copy points at the original's path")
        for target in targets:
            self.assertIsNotNone(out.getElementById(target[1:]), target)
        outlines = [p for p in out.xpath(".//svg:path")
                    if "inkscape:offset" in (p.get(
                        "{http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd}type") or "")
                    or p.get("{http://www.w3.org/1999/xlink}href")]
        linked = [p.get("{http://www.w3.org/1999/xlink}href") for p in outlines]
        self.assertEqual(len(set(linked)), 2,
                         "the copy's linked outline points at the original")

    def test_sheet_moves_a_clipped_group_as_a_whole(self):
        # the clip path lives in the group's own space: the group has to move
        # (and be duplicated) together with its parts
        svg = svg_document(
            '<defs><clipPath id="c1">'
            '<rect x="20" y="30" width="40" height="40"/></clipPath></defs>'
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<g id="clipped" clip-path="url(#c1)" data-sticker="s1">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" data-sticker="s1" '
            'd="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--all_objects=true", "--copies=2", "--gap_x=4",
                 "--gap_y=4", "--margin=10"],
                svg,
            )
        )
        self.assertEqual(len(out.xpath(".//svg:g[@clip-path]")), 2)
        self.assertEqual(len(out.xpath(".//svg:image")), 2)
        self.assertEqual(len(self.cut_paths(out)), 2)

    def test_sheet_moves_a_filtered_group_as_a_whole(self):
        # the drop shadow is rendered over the group's box: copies inside one
        # group would make that box span the sheet and blur the effect
        svg = svg_document(
            '<defs><filter id="f1">'
            '<feGaussianBlur stdDeviation="1"/></filter></defs>'
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<g id="filtered" style="filter:url(#f1)" data-sticker="s1">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" data-sticker="s1" '
            'd="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--all_objects=true", "--copies=2", "--gap_x=4",
                 "--gap_y=4", "--margin=10"],
                svg,
            )
        )
        filtered = [g for g in out.xpath(".//svg:g")
                    if "filter:url(#f1)" in (g.get("style") or "")]
        self.assertEqual(len(filtered), 2)
        self.assertEqual(len(out.xpath(".//svg:image")), 2)
        self.assertEqual(len(self.cut_paths(out)), 2)

    def test_repeated_marker_keeps_two_stickers_apart(self):
        # Ctrl+D copies the marker too: two separate stickers share one name
        body = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="10" y="10" width="30" height="30" '
            'data-sticker="s1" xlink:href="blob.png"/>'
            '<image id="img2" x="100" y="10" width="30" height="30" '
            'data-sticker="s1" xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" data-sticker="s1" '
            'd="M 10,10 L 40,10 L 40,40 L 10,40 Z" '
            'style="fill:none;stroke:#ff0000"/>'
            '<path id="cut2" data-sticker="s1" '
            'd="M 100,10 L 130,10 L 130,40 L 100,40 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(self.run_extension(
            "sticker_sheet.py",
            ["--id=img1", "--id=cut1", "--id=img2", "--id=cut2",
             "--copies=1", "--gap_x=2", "--gap_y=2", "--margin=5"],
            body))
        self.assertEqual(len(out.xpath(".//svg:image")), 2)
        self.assertEqual(len(self.cut_paths(out)), 2)

    def test_sheet_balances_the_last_page(self):
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=49", "--gap_x=4",
                 "--gap_y=4", "--margin=10", "--fill=false"],
                self.sheet_document(),
            )
        )
        pages = out.namedview.get_pages()
        self.assertEqual(len(pages), 3)
        per_page = []
        for index in range(len(pages)):
            left, top, width, height = sx.page_rect(out, index)
            box = inkex.BoundingBox((left, left + width), (top, top + height))
            per_page.append(sum(
                1 for el in out.xpath(".//svg:image")
                if box.left <= self.bbox(el)[0] < box.left + box.width))
        self.assertEqual(sorted(per_page), [16, 16, 17])

    def test_sheet_ignores_the_named_view(self):
        body = svg_document(
            '<sodipodi:namedview id="nv" pagecolor="#ffffff" '
            'inkscape:document-units="mm" xmlns:sodipodi='
            '"http://sodipodi.sourceforge.net/DTD/sodipodi-0.0.dtd"/>'
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--all_objects=true", "--copies=1", "--margin=10"], body))
        self.assertEqual(len(out.xpath(".//svg:image")), 1)
        self.assertEqual(len(self.cut_paths(out)), 1)

    def test_sheet_can_arrange_everything_without_a_selection(self):
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/>'
            '<image id="img2" x="100" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/>'
            '<path id="cut2" d="M 100,30 L 140,30 L 140,70 L 100,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--all_objects=true", "--copies=1", "--gap_x=1", "--gap_y=1",
                 "--margin=10"],
                svg,
            )
        )
        self.assertEqual(len(out.xpath(".//svg:image")), 2)
        self.assertEqual(len(self.cut_paths(out)), 2)

    def test_sheet_reports_what_it_could_not_place(self):
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/>'
            '<path id="empty1" d=""/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Mark">'
            '<path id="mark1" d="M 0,0 L 5,0" data-type="sheet-mark"/></g>'
        )
        result = self.run_extension(
            "sticker_sheet.py",
            ["--id=img1", "--id=cut1", "--id=empty1", "--id=mark1",
             "--copies=1", "--margin=10"],
            svg)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        message = result.stderr.decode("utf-8", "replace")
        self.assertIn("Mark layer", message)
        self.assertIn("no measurable size", message)
        report = self.tmp / "doc_sticker_sheet_skipped.txt"
        self.assertTrue(report.exists(), "diagnostic file missing")
        text = report.read_text(encoding="utf-8")
        self.assertIn("mark1", text)
        self.assertIn("empty1", text)

    def test_sheet_can_nest_stickers(self):
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=2", "--gap_x=1",
                 "--gap_y=1", "--margin=4", "--nest=true"],
                self.sheet_document(),
            )
        )
        self.assertEqual(len(self.cut_paths(out)), 2)
        self.assertEqual(len(out.namedview.get_pages()), 1)

    def test_sheet_run_twice_keeps_the_same_placement(self):
        args = ["--all_objects=true", "--copies=1", "--gap_x=1", "--gap_y=1",
                "--margin=4", "--nest=true", "--save_files=false"]
        first = self.run_extension("sticker_sheet.py", args,
                                   self.sheet_document())
        second = self.run_extension("sticker_sheet.py", args,
                                    first.stdout.decode("utf-8"))
        one = self.load(first)
        two = self.load(second)
        self.assertEqual(len(one.namedview.get_pages()),
                         len(two.namedview.get_pages()))
        transforms = lambda svg: sorted(
            element.get("transform") or "" for element in self.cut_paths(svg))
        self.assertEqual(transforms(one), transforms(two))

    def test_sheet_can_skip_the_per_page_files(self):
        self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=30", "--gap_x=4",
                 "--gap_y=4", "--margin=10", "--save_files=false"],
                self.sheet_document(),
            )
        )
        self.assertFalse((self.tmp / "doc_sheets").exists())

    def test_sheet_drops_empty_pages_and_their_files(self):
        two_pages = svg_document(
            '<sodipodi:namedview id="nv" xmlns:sodipodi='
            '"http://sodipodi.sourceforge.net/DTD/sodipodi-0.0.dtd">'
            '<inkscape:page x="0" y="0" width="210" height="297"/>'
            '<inkscape:page x="210" y="0" width="210" height="297"/>'
            '</sodipodi:namedview>'
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        folder = self.tmp / "doc_sheets"
        folder.mkdir()
        (folder / "doc_sheet2.svg").write_text("<!-- stale page -->")
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=1", "--margin=10",
                 "--page=1"],
                two_pages,
            )
        )
        self.assertEqual(len(out.namedview.get_pages()), 1)
        # a single page needs no per-page copies, so nothing is written
        self.assertFalse((folder / "doc_sheet1.svg").exists())
        self.assertFalse((folder / "doc_sheet2.svg").exists(),
                         "stale page file was not removed")

    def test_sheet_keeps_overlapping_stickers_apart(self):
        # two stickers whose artwork overlaps: two cut contours, so two units
        svg = svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Layer 1">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/>'
            '<image id="img2" x="40" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/>'
            '<path id="cut2" d="M 40,30 L 80,30 L 80,70 L 40,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=img2", "--id=cut1", "--id=cut2",
                 "--copies=1", "--gap_x=4", "--gap_y=4", "--margin=10"],
                svg,
            )
        )
        boxes = sorted(self.bbox(path) for path in self.cut_paths(out))
        self.assertEqual(len(boxes), 2)
        self.assertGreater(abs(boxes[0][0] - boxes[1][0]), 30.0,
                           "the two stickers were merged into one unit")

    def test_sheet_drops_a_page_that_only_has_hidden_objects(self):
        svg = svg_document(
            '<sodipodi:namedview id="nv" xmlns:sodipodi='
            '"http://sodipodi.sourceforge.net/DTD/sodipodi-0.0.dtd">'
            '<inkscape:page x="0" y="0" width="210" height="297"/>'
            '<inkscape:page x="210" y="0" width="210" height="297"/>'
            '</sodipodi:namedview>'
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Old" '
            'style="display:none">'
            '<rect x="260" y="30" width="60" height="60"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=1", "--margin=10"],
                svg,
            )
        )
        self.assertEqual(len(out.namedview.get_pages()), 1)

    def test_sheet_drops_a_page_kept_alive_only_by_a_group(self):
        # the layer group spans both pages (a hidden object far right), but
        # only page 1 has something visible
        svg = svg_document(
            '<sodipodi:namedview id="nv" xmlns:sodipodi='
            '"http://sodipodi.sourceforge.net/DTD/sodipodi-0.0.dtd">'
            '<inkscape:page x="0" y="0" width="210" height="297"/>'
            '<inkscape:page x="210" y="0" width="210" height="297"/>'
            '</sodipodi:namedview>'
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/>'
            '<rect x="300" y="30" width="20" height="20" '
            'style="display:none"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=1", "--margin=10"],
                svg,
            )
        )
        self.assertEqual(len(out.namedview.get_pages()), 1)

    def test_page_files_start_at_the_origin(self):
        body = svg_document(
            '<sodipodi:namedview id="nv" xmlns:sodipodi='
            '"http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd">'
            '<inkscape:page x="0" y="0" width="210" height="297"/>'
            '<inkscape:page x="210" y="0" width="210" height="297"/>'
            '</sodipodi:namedview>'
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=30", "--gap_x=4",
                 "--gap_y=4", "--margin=10"],
                body,
            )
        )
        folder = self.tmp / "doc_sheets"
        for path in sorted(folder.glob("doc_sheet*.svg")):
            root = inkex.load_svg(io.BytesIO(path.read_bytes())).getroot()
            self.assertEqual(root.get("viewBox"), "0 0 210 297", path.name)
            page = root.namedview.get_pages()[0]
            self.assertIn(float(page.get("x")), (0.0,), path.name)
            self.assertIn(float(page.get("y")), (0.0,), path.name)
            # the layers stay layers: the shift is on them, not on a wrapper
            self.assertEqual(root.xpath("./svg:g[@id='page-origin']"), [], path.name)
            labels = [g.get("{http://www.inkscape.org/namespaces/inkscape}label")
                      for g in root.xpath("./svg:g") if g.get(
                          "{http://www.inkscape.org/namespaces/inkscape}groupmode")
                      == "layer"]
            self.assertIn("Art", labels, path.name)
            # the content is inside the page, not left at the page's old place
            for element in root.xpath(".//svg:image"):
                left = self.bbox(element)[0]
                self.assertGreaterEqual(left, 0.0, path.name)
                self.assertLess(left, 210.0, path.name)

    def test_page_files_hold_exactly_one_page(self):
        # Inkscape writes the sodipodi-0.dtd namespace (not sodipodi-0.0.dtd)
        body = svg_document(
            '<sodipodi:namedview id="nv" xmlns:sodipodi='
            '"http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd">'
            '<inkscape:page x="0" y="0" width="210" height="297"/>'
            '<inkscape:page x="210" y="0" width="210" height="297"/>'
            '</sodipodi:namedview>'
            '<g inkscape:groupmode="layer" inkscape:label="Art">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000"/></g>'
        )
        self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=30", "--gap_x=4",
                 "--gap_y=4", "--margin=10"],
                body,
            )
        )
        folder = self.tmp / "doc_sheets"
        files = sorted(folder.glob("doc_sheet*.svg"))
        self.assertGreaterEqual(len(files), 2)
        for path in files:
            root = inkex.load_svg(io.BytesIO(path.read_bytes())).getroot()
            pages = [el for el in root.iter() if el.tag.endswith("}page")]
            self.assertEqual(len(pages), 1, path.name)

    # --- equal size ----------------------------------------------------

    def size_document(self):
        return svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Layer 1">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/>'
            '<image id="img2" x="100" y="30" width="80" height="40" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000;stroke-width:2"/>'
            '<path id="cut2" d="M 100,30 L 180,30 L 180,70 L 100,70 Z" '
            'style="fill:none;stroke:#ff0000;stroke-width:2"/></g>'
        )

    def test_equal_size_makes_cut_heights_match(self):
        out = self.load(
            self.run_extension(
                "sticker_size.py",
                ["--id=img1", "--id=cut1", "--id=img2", "--id=cut2",
                 "--mode=height", "--target=50", "--measure=auto",
                 "--align=bottom"],
                self.size_document(),
            )
        )
        boxes = sorted(self.bbox(path) for path in self.cut_paths(out))
        self.assertEqual(len(boxes), 2)
        for box in boxes:
            self.assertAlmostEqual(box[3] - box[1], 50.0, delta=0.4)
        self.assertAlmostEqual(boxes[0][3], boxes[1][3], delta=0.4)
        self.assertAlmostEqual(boxes[0][2] - boxes[0][0], 50.0, delta=0.6)
        self.assertAlmostEqual(boxes[1][2] - boxes[1][0], 100.0, delta=1.0)
        for path in self.cut_paths(out):
            self.assertIn("stroke-width", path.get("style"))

    def test_equal_size_measures_the_artwork_of_a_picture_with_background(self):
        import sticker_size
        write_photo(self.tmp / "photo.jpg")
        svg = svg_document(
            '<image id="img1" x="10" y="20" width="100" height="100" '
            'xlink:href="photo.jpg"/>'
        )
        out = self.load(
            self.run_extension(
                "sticker_size.py",
                ["--id=img1", "--mode=height", "--target=50", "--measure=auto"],
                svg,
            )
        )
        image = out.xpath(".//svg:image")[0]
        box = sticker_size._image_ink_box(image, str(self.tmp / "doc.svg"))
        self.assertAlmostEqual(box[3] - box[1], 50.0, delta=0.8)
        self.assertAlmostEqual(box[2] - box[0], 62.5, delta=1.2)

    def test_equal_size_can_leave_smaller_pictures_alone(self):
        out = self.load(
            self.run_extension(
                "sticker_size.py",
                ["--id=img1", "--id=cut1", "--mode=height", "--target=500",
                 "--never_enlarge=true"],
                self.size_document(),
            )
        )
        boxes = [self.bbox(path) for path in self.cut_paths(out)]
        self.assertAlmostEqual(boxes[0][3] - boxes[0][1], 40.0, delta=0.3)
        self.assertAlmostEqual(boxes[0][2] - boxes[0][0], 40.0, delta=0.3)

    # --- equal size ----------------------------------------------------

    def size_document(self):
        return svg_document(
            '<g inkscape:groupmode="layer" inkscape:label="Layer 1">'
            '<image id="img1" x="20" y="30" width="40" height="40" '
            'xlink:href="blob.png"/>'
            '<image id="img2" x="100" y="30" width="80" height="40" '
            'xlink:href="blob.png"/></g>'
            '<g inkscape:groupmode="layer" inkscape:label="Cut">'
            '<path id="cut1" d="M 20,30 L 60,30 L 60,70 L 20,70 Z" '
            'style="fill:none;stroke:#ff0000;stroke-width:2"/>'
            '<path id="cut2" d="M 100,30 L 180,30 L 180,70 L 100,70 Z" '
            'style="fill:none;stroke:#ff0000;stroke-width:2"/></g>'
        )

    def test_equal_size_makes_cut_heights_match(self):
        out = self.load(
            self.run_extension(
                "sticker_size.py",
                ["--id=img1", "--id=cut1", "--id=img2", "--id=cut2",
                 "--mode=height", "--target=50", "--measure=auto",
                 "--align=bottom"],
                self.size_document(),
            )
        )
        boxes = sorted(self.bbox(path) for path in self.cut_paths(out))
        self.assertEqual(len(boxes), 2)
        for box in boxes:
            self.assertAlmostEqual(box[3] - box[1], 50.0, delta=0.4)
        self.assertAlmostEqual(boxes[0][3], boxes[1][3], delta=0.4)
        self.assertAlmostEqual(boxes[0][2] - boxes[0][0], 50.0, delta=0.6)
        self.assertAlmostEqual(boxes[1][2] - boxes[1][0], 100.0, delta=1.0)
        for path in self.cut_paths(out):
            self.assertIn("stroke-width", path.get("style"))

    def test_equal_size_measures_the_artwork_of_a_picture_with_background(self):
        import sticker_size
        write_photo(self.tmp / "photo.jpg")
        svg = svg_document(
            '<image id="img1" x="10" y="20" width="100" height="100" '
            'xlink:href="photo.jpg"/>'
        )
        out = self.load(
            self.run_extension(
                "sticker_size.py",
                ["--id=img1", "--mode=height", "--target=50", "--measure=auto"],
                svg,
            )
        )
        image = out.xpath(".//svg:image")[0]
        box = sticker_size._image_ink_box(image, str(self.tmp / "doc.svg"))
        self.assertAlmostEqual(box[3] - box[1], 50.0, delta=0.8)
        self.assertAlmostEqual(box[2] - box[0], 62.5, delta=1.2)

    def test_equal_size_can_leave_smaller_pictures_alone(self):
        out = self.load(
            self.run_extension(
                "sticker_size.py",
                ["--id=img1", "--id=cut1", "--mode=height", "--target=500",
                 "--never_enlarge=true"],
                self.size_document(),
            )
        )
        boxes = [self.bbox(path) for path in self.cut_paths(out)]
        self.assertAlmostEqual(boxes[0][3] - boxes[0][1], 40.0, delta=0.3)
        self.assertAlmostEqual(boxes[0][2] - boxes[0][0], 40.0, delta=0.3)


    def test_sheet_can_put_pages_below(self):
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=30", "--gap_x=4",
                 "--gap_y=4", "--margin=10", "--page_flow=below",
                 "--fill=false"],
                self.sheet_document(),
            )
        )
        pages = out.namedview.get_pages()
        self.assertEqual(len(pages), 2)
        left, top, width, height = sx.page_rect(out, 1)
        second = inkex.BoundingBox((left, left + width), (top, top + height))
        self.assertAlmostEqual(second.left, 0.0, delta=1e-6)
        self.assertAlmostEqual(second.top, 297.0, delta=1e-6)
        tops = [self.bbox(el)[1] for el in out.xpath(".//svg:image")]
        self.assertEqual(sum(1 for top in tops if top >= 297.0), 15)

    def test_sheet_ignores_mark_layer_when_repeating(self):
        body = self.sheet_document().replace("</svg>", "")
        body += (
            '<g inkscape:groupmode="layer" inkscape:label="Mark">'
            '<path d="M 0,0 L 5,0" data-type="sheet-mark"/></g></svg>'
        )
        out = self.load(
            self.run_extension(
                "sticker_sheet.py",
                ["--id=img1", "--id=cut1", "--copies=2", "--margin=10"],
                body,
            )
        )
        self.assertEqual(len(out.xpath(".//svg:image")), 2)
        self.assertEqual(len(sx.find_layer(out, "Mark").xpath("./svg:path")), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
