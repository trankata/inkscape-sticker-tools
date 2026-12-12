# Inkscape Sticker Tools

Two Inkscape extensions for preparing die-cut stickers:

1. **Trace Transparent Image** – traces the alpha outline of transparent
   PNG/WebP artwork and draws a red cutting contour in a `Cut` layer.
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

### 1. Trace Transparent Image

1. Place one or more **transparent PNG/WebP** images in the document.
2. Select the images (or a group that contains them).
3. **Extensions → Sticker Tools → Trace Transparent Image**.

| Option | Meaning |
|---|---|
| Alpha threshold | Alpha value (0–255) that counts as “ink”. 128 is a good default. |
| Cut contour | Draw (or skip) the red cutting path in the `Cut` layer. |
| Cut offset (mm) | Distance from the artwork edge to the cut line. Default 1 mm, `0` cuts exactly on the edge. |
| Printed background 1/2 | Coloured shapes placed under the image: printed, never cut. |
| Background offset (mm) | How far each printed background grows past the artwork edge. It should be wider than the cut offset. |
| Background colour | Fill of that printed shape — this is how you colour the border. |

Offsets, in plain words:

```
        ┌──────────── background 2 (print, e.g. 7 mm)
        │ ┌────────── background 1 (print, e.g. 4 mm)
        │ │ ┌──────── cut line   (e.g. 1 mm)
        │ │ │ ┌────── artwork edge
        ▼ ▼ ▼ ▼
   ····█████████····
```

The cut line and the printed backgrounds share the same silhouette: the alpha
edge with transparent holes filled. Rotated, scaled and skewed images are
traced in place — the contours follow the image's own transform.

The printed backgrounds are inserted directly **under** the image (same layer),
so they print beneath the artwork and never reach the cutter.

### 2. Sticker Sheet

1. Select the artwork **together with its red `Cut` contour and printed
   backgrounds** — a rubber-band selection around the sticker does exactly
   that. Select copy for copy: whatever you leave out is not repeated.
2. **Extensions → Sticker Tools → Sticker Sheet**.

| Option | Meaning |
|---|---|
| Copies | How many stickers the sheet holds. |
| Columns | `0` fits as many columns as the page allows. |
| Spacing X/Y (mm) | Gap between neighbouring stickers. |
| Page margin (mm) | Border kept free on every side of the page. |
| Registration marks | Adds four L-shaped corners in the `Mark` layer, around the page margin (arms point outwards, so they never cross the artwork). |

Copies keep their original layers, so the contours stay in `Cut` and the
artwork stays where it was. The grid is centred in the page margin.

If the copies cannot fit, the extension refuses and says how many fit — it
never places stickers off the page and never spreads them over several pages,
because one Inkscape page is one cutting job.

### 3. Cut

Run **Extensions → SkyCutD24 Tools → SkyCut D24 [v5 FIXED]** on the sheet.
Red is cut last; enable *Use markers* there if you asked for registration
marks.

## Limitations

- Only transparent artwork is traced. A white-background / opaque tracer is
  the next tool.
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
