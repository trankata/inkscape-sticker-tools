# Inkscape Sticker Tools

Inkscape helpers for sticker preparation. The first tool traces the **alpha
outline** of transparent images and creates a red cut contour in a `Cut`
layer.

## Requirements

- Inkscape 1.x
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

Restart Inkscape.

## Use

1. Place one or more **transparent PNG/WebP** images in the document.
2. Select them.
3. **Extensions → Sticker Tools → Trace Transparent Image**.
4. The extension creates/uses a `Cut` layer with a red contour.
5. Run the SkyCut D24 extension on the result.

The contour follows the alpha edge. Transparent holes inside the image are
filled, so the cut line is the outer silhouette.

## Limitations

- Rotated images are refused for now.
- Opaque/white backgrounds are not removed yet; that is the next tool.
- `potrace` must be installed.
