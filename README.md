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
| Cut contour | Draw (or skip) the red cutting path in the `Cut` layer. |
| Cut offset (mm) | Distance from the artwork edge to the cut line. Default 1 mm; `0` cuts exactly on the edge. |
| Printed background | A coloured shape under the image: printed, never cut. |
| Background offset (mm) | How far the printed shape grows past the artwork edge. Keep it wider than the cut offset. |
| Background colour | Fill of that printed shape — this is how you colour the border. |

So for a 3 mm coloured border: **cut offset 1 mm**, **background offset 4 mm**.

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

1. Select the stickers **together with their red `Cut` contours and printed
   backgrounds** — a rubber-band selection around them does exactly that.
   Whatever you leave out is not repeated.
2. **Extensions → Sticker Tools → Sticker Sheet**.

Every sticker in the selection is recognised on its own (its artwork, its
printed background and its cut contour overlap, so they stay together), and
several kinds can share one sheet.

| Option | Meaning |
|---|---|
| Copies of each sticker | How many copies every sticker kind gets. 4 kinds x 5 copies = 20 cells. |
| Columns | `0` puts one row of kinds when they fit side by side, otherwise fits as many columns as possible. |
| Spacing X/Y (mm) | Gap between neighbouring stickers. |
| Page margin (mm) | Border kept free on every side of the page. |

The grid is centred in the page margin, smaller stickers are centred in their
cell, and copies keep their original layers: contours stay in `Cut`, printed
backgrounds stay under their artwork.

If the copies cannot fit, the extension refuses and says how many fit — it
never places stickers off the page and never spreads them over several pages,
because one Inkscape page is one cutting job.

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
- One sheet per page; for more copies, repeat on a second document or use a
  bigger page.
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
