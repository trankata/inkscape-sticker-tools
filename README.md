# Inkscape Sticker Tools

Two Inkscape extensions for preparing die-cut stickers:

1. **Trace Image (PNG / JPG)** – traces the outline of transparent PNG/WebP
   artwork (by alpha) or of opaque images such as JPG (by removing the plain
   background): a red cutting contour in a `Cut` layer, plus an optional
   printed background offset (bleed) under the image.
2. **Sticker Sheet** – repeats the sticker as a grid on the page, ready for
   the SkyCut D24 extension.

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

So for a 3 mm coloured border: **cut offset 1 mm**, **background offset 4 mm**.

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

### 2. Sticker Sheet

1. Select **only the stickers that this page should hold** — artwork, red
   `Cut` contour and printed background together (a rubber-band selection
   around them does that). Whatever you leave out stays where it is.
2. **Extensions → Sticker Tools → Sticker Sheet**.

| Option | Meaning |
|---|---|
| Copies of each sticker | How many copies every selected sticker gets. |
| Columns | `0` puts one row of kinds when they fit side by side, otherwise fits as many columns as possible. |
| Spacing X/Y (mm) | Exact gap between neighbouring stickers, measured on the outline that includes the printed background, so bleeds never touch. It does not depend on the sticker sizes. |
| Page margin (mm) | Border kept free on every side of the page. |
| Arrange everything in the document | Ignores the selection and arranges every sticker in the document (the Mark layer is still left alone). Handy when a selection does not pick everything up. |
| Put the sheet on page | 1 = first page. More pages are added when the copies do not fit. |
| New pages go | `to the right` (default) or `below`. |
| Turn stickers 90° | Turns a sticker only when it does not fit the other way. Note that it is printed sideways too. |
| Save one cut-ready SVG per page | Writes `mydoc_sheet1.svg` ... into a `mydoc_sheets/` folder next to the document. |

So the page content is your choice: run the tool again per page with another
selection and another page number.

When the document has more than one page the extension also writes one
cut-ready SVG per page next to the document
(`mydoc_sheet1.svg`, `mydoc_sheet2.svg`, …). Use the multi-page document for
printing and the `_sheetN.svg` files for cutting, one sheet per job — the
SkyCut extension always cuts one page, so it must not see the other pages.

If the copies cannot fit on the page, extra pages are added and the grid
continues there. Copies keep their layers: contours stay in `Cut`, printed
backgrounds stay under their artwork.

### 3. Cut

Run **Extensions → SkyCutD24 Tools → SkyCut D24 [v5 FIXED]** on the sheet.
Red is cut last. If you need L-shaped registration marks, use SkyCut's
*Corner Markers* extension — it fills the `Mark` layer, which Sticker Sheet
never touches.

## Limitations

- Background removal expects a plain, fairly uniform background (white or one
  colour). Photos with busy backgrounds are not supported.
- On low-resolution opaque artwork the anti-aliased edge (blended with the old
  background) stays part of the picture and can print as a faint light rim
  just inside the cut line. High-resolution artwork does not show it.
- A page is cut on its own: use the `_sheetN.svg` files for the cutter when
  the document has several pages.
- `potrace` must be installed.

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
