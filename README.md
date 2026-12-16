# Inkscape Sticker Tools

Two Inkscape extensions for preparing die-cut stickers:

1. **Trace Image (PNG / JPG)** – traces the outline of transparent PNG/WebP
   artwork (by alpha) or of opaque images such as JPG (by removing the plain
   background): a red cutting contour in a `Cut` layer, plus an optional
   printed background offset (bleed) under the image.
2. **Sticker Sheet** – arranges the stickers on pages with exact gaps, ready
   for the SkyCut D24 extension.

Both keep the conventions of
[inkscape-skycut-d24](https://github.com/trankata/inkscape-skycut-d24):
cutting paths live in a layer named exactly `Cut`, registration marks in a
layer named exactly `Mark`.

## Requirements

- Inkscape 1.x (developed and tested on 1.4)
- Python 3
- `potrace` CLI
- Python packages used by Inkscape: Pillow, NumPy, SciPy

On Linux:

```bash
sudo apt install potrace python3-pil python3-numpy python3-scipy
```

## Install

```bash
./install.sh
```

Restart Inkscape. Everything lands in
`~/.config/inkscape/extensions/sticker_tools/`.

## Use

### 1. Trace Image (PNG / JPG)

1. Place one or more **transparent PNG/WebP** images in the document.
2. Select the images (or a group that contains them).
3. **Extensions → Sticker Tools → Trace Image (PNG / JPG)**.

| Option | Meaning |
|---|---|
| Alpha threshold | Alpha value (0–255) that counts as “ink”. 128 is a good default. |
| Background tolerance | For opaque images (JPG, or a background baked into the PNG): how far a pixel may differ from the border colour and still count as background. 0–100, default 16. |
| Split into separate stickers | One picture holding several designs (a sheet of characters, for example) becomes one sticker per design, each with its own artwork, printed background and cut contour. |
| Cut contour | Draw (or skip) the red cutting path in the `Cut` layer. |
| Cut offset (mm) | Distance from the artwork edge to the cut line. Default 1 mm; `0` cuts exactly on the edge. |
| Printed background | A coloured shape under the image: printed, never cut. |
| Background offset (mm) | How far the printed shape grows past the artwork edge. Keep it wider than the cut offset. |
| Background colour | Fill of that printed shape — this is how you colour the border. |

So for a 3 mm coloured border: **cut offset 1 mm**, **background offset 4 mm**
(to get the topper look — 2 mm cut, then 1 mm more for the background —
use cut offset 2 mm and background offset 3 mm).

**A group of mixed objects** (vectors, pictures and text together — a topper)
is traced as one sticker: the selection is rendered, its outer silhouette
traced, and the cut contour and the printed background follow the whole
composition. The artwork is left as it is; the parts and the new outline share
a sticker marker, so Sticker Sheet treats them as one sticker.

With **Split into separate stickers** every separate shape of the picture is
cut out: the artwork is cropped to that shape with everything else made
transparent, and it gets its own red contour and printed background. The
original image is replaced by the stickers (undo brings it back).

**Transparent or not?** Transparent PNG/WebP is traced by its alpha channel.
An opaque image is handled automatically: the background colour is taken from
the image border, everything close to it that is connected to the border is
removed, and light areas *enclosed* by the artwork stay part of the sticker
(so a white eye in a character is not cut out). Raise the *background
tolerance* when scanning a JPG with compression noise around the edge; the
edge is also smoothed over about 0.35 mm so JPEG noise does not become a
ragged cut line. With opaque artwork the background is clipped away from the
printed picture as well, so the printed background colour shows around it.

The cut line and the printed background share one silhouette: the outer edge
of the artwork with transparent holes filled. Rotated, scaled and skewed images are traced in
place — the contours follow the image's own transform. The printed background
is inserted directly **under** the image in the same layer, so it prints
beneath the artwork and never reaches the cutter.

### 2. Equal Size (normalize heights)

Makes the selected pictures or stickers the same height (or width), keeping
their proportions. Run it before tracing to get equal artwork (then the cut
offset and the printed border are equal too), or after tracing to make the
finished stickers equal — in that case measure by the cut line.

| Option | Meaning |
|---|---|
| Equalise | Height or width. |
| Target size (mm) | The size every sticker gets. |
| Measure by | `auto` uses the cut contour when there is one, otherwise the visible artwork; for a picture with a background that background is removed first. `cut line` and `artwork` force one of them. |
| Align after scaling | Nothing, bottom edges, top edges or centres. |
| Never enlarge | Leaves pictures that are smaller than the target alone, with a note. |
| Resize everything in the document | Ignores the selection and resizes every picture or sticker in the document (the `Mark` layer is still left alone). |

Traced stickers are scaled as a whole, so the contour and the printed
background stay around the artwork, and the cut stroke goes back to 0.25 mm.
Every run writes what it measured and the factor it used to
`sticker_tools_size_last_run.txt` next to the extension.

### 3. Sticker Sheet

1. Select **only the stickers that this page should hold** — artwork, red
   `Cut` contour and printed background together (a rubber-band selection
   around them does that). Whatever you leave out stays where it is.
2. **Extensions → Sticker Tools → Sticker Sheet**.

| Option | Meaning |
|---|---|
| Copies of each sticker | How many copies every selected sticker gets. |
| Columns | `0` packs as many as fit, filling the space under shorter stickers. A number forces a fixed number of columns per row. |
| Spacing X/Y (mm) | Exact gap between neighbouring stickers, measured on the outline that includes the printed background, so bleeds never touch. It does not depend on the sticker sizes. |
| Page margin (mm) | Border kept free on every side of the page. |
| Arrange everything in the document | Ignores the selection and arranges every sticker in the document (the Mark layer is still left alone). Handy when a selection does not pick everything up. |
| Put the sheet on page | 1 = first page. More pages are added when the copies do not fit. |
| Fill every page before starting the next | On (default): pages are filled one after another, so only the last one is sparse. Off: the stickers are spread evenly over the pages instead. |
| New pages go | `to the right` (default) or `below`. |
| Nest (turn stickers to any angle) | Off by default. Places every sticker by its real silhouette — upright, sideways or leaning up to 45° either way (multiples of 15°) — with the gap kept between the printed outlines. Slower, and the sheet looks less neat. Falls back to the plain packing when that needs fewer pages. |
| Turn stickers 90° | Turns a sticker only when it does not fit the other way. Note that it is printed sideways too. |
| Save one cut-ready SVG per page | Writes `mydoc_sheet1.svg` ... into a `mydoc_sheets/` folder next to the document. |

So the page content is your choice: run the tool again per page with another
selection and another page number.

When the document has more than one page the extension also writes one
cut-ready SVG per page into a `mydoc_sheets/` folder next to the document
(`mydoc_sheet1.svg`, `mydoc_sheet2.svg`, …). Use the multi-page document for
printing and the `_sheetN.svg` files for cutting, one sheet per job — the
SkyCut extension always cuts one page, so it must not see the other pages.
Each of those files holds exactly one page, empty pages get no file, files of
pages that no longer exist are removed, and the folder disappears when a single
page is left. Empty pages at the end of the document are dropped as well, so
pages do not pile up across runs.

If the copies cannot fit on the page, extra pages are added and the packing
continues there. Copies keep their layers: contours stay in `Cut`, printed
backgrounds stay under their artwork, and the `data-sticker` marker keeps the
parts of a sticker together.

### 4. Cut

Run **Extensions → SkyCutD24 Tools → SkyCut D24 [v5 FIXED]** on the sheet.
Red is cut last. If you need L-shaped registration marks, use SkyCut's
*Corner Markers* extension — it fills the `Mark` layer, which Sticker Sheet
never touches.

## How the sheet is packed

- Gaps are exact and measured on the printed outline, so bleeds never touch.
- Automatic packing uses a skyline: each sticker goes to the lowest place it
  fits, which closes the gaps left next to taller stickers instead of starting
  a new row.
- A sticker is turned 90° only when that is the only way to fit it (the
  option can be switched off).
- When the last page would be nearly empty the stickers are spread evenly over
  the pages instead.

## Diagnostics

- `~/.config/inkscape/extensions/sticker_tools/sticker_tools_last_run.txt`:
  page rectangles and the visible objects on each page of the last sheet run.
- `~/.config/inkscape/extensions/sticker_tools/sticker_tools_size_last_run.txt`:
  what Equal Size measured for every sticker and the factor it applied.
- `<document>_sticker_sheet_skipped.txt`: objects left in place because they are
  in the `Mark` layer or have no measurable size.

## Limitations

- Background removal expects a plain, fairly uniform background (white or one
  colour). Photos with busy backgrounds are not supported.
- On low-resolution opaque artwork the anti-aliased edge (blended with the old
  background) stays part of the picture and can print as a faint light rim
  just inside the cut line. High-resolution artwork does not show it.
- A page is cut on its own: use the `_sheetN.svg` files for the cutter when
  the document has several pages.
- `potrace` must be installed.
- Hidden layers/objects are ignored both when trimming empty pages and when
  writing per-page files.
- Inkscape reads `.inx` files (the menu entries) only at start-up: restart it
  after installing. The `.inx` root namespace must be
  `http://www.inkscape.org/namespace/inkscape/extension`.

## Tests

```bash
python3 -m unittest discover -s tests -p 'test_core.py' -v      # no Inkscape needed
PYTHONPATH=/usr/share/inkscape/extensions \
  python3 -m unittest discover -s tests -p 'test_extensions.py' -v
```

The second suite drives both extensions headlessly (same stdin/stdout protocol
Inkscape uses) and is skipped when Inkscape's `inkex` is not importable.

## Uninstall

```bash
./uninstall.sh
```
