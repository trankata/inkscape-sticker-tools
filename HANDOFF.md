# Inkscape Sticker Tools — handoff

State as of the last session (33 stickers, 3 pages, all 60 mm tall, verified).

Three commands under **Extensions → Sticker Tools**:

| Command | Purpose |
|---|---|
| Trace Image (PNG / JPG) | turns artwork into a sticker: red contour in `Cut`, optional printed background, rotation/scale aware, optional split of a sheet into separate stickers |
| Trace Composition (outer outline) | one contour around a mixed composition (vectors + pictures + text), with an optional printed background |
| Equal Size (normalize heights) | scales pictures or whole stickers to one height (or width) |
| Sticker Sheet | arranges stickers on pages with exact gaps, balanced pages, one cut-ready SVG per page |

Then cut with **Extensions → SkyCutD24 Tools → SkyCut D24 [v5 FIXED]**.

## The workflow that works

1. Import the pictures (PNG with alpha, or JPG / scanned art with a plain background).
2. **Equal Size** — 60 mm height, *Measure by auto*, *Resize everything in the
   document* ticked, *Align after scaling: bottom edges* (optional).
3. **Trace Image** — cut offset 1 mm, printed background 2–4 mm, `Split into
   separate stickers` only for a sheet holding several designs.
4. **Sticker Sheet** — copies per kind, gaps in mm, *Arrange everything in the
   document*, page 1; more pages appear automatically.
5. Print the document, cut the `_sheets/mydoc_sheetN.svg` files one at a time.

Equalizing before tracing keeps the offset and the border identical for every
sticker; equalizing after tracing works too, but then measure by **cut line**.

## Rules the code relies on

- Cutting paths live in a layer named exactly `Cut` (SkyCut convention), marks
  in `Mark`. Sticker Sheet never touches `Mark`.
- Traced stickers carry `data-sticker="stickerNNNN"` on their picture, printed
  background and contour, so parts stay together even when outlines touch.
  Copies get `stickerNNNN#<n>`; the marker is kept, so a later run still knows
  what belongs together.
- Stickers written before the marker existed are grouped around their cut
  contour: one contour = one sticker, artwork attached to the contour that
  contains it.
- Sizes are measured on what prints: the cut contour when there is one, else
  the printed background, else the visible picture (clip path or alpha).
- Pages: new pages are added to the right by default; empty pages at the end
  are dropped; per-page files are written only for pages that hold something,
  stale ones are removed, and the folder disappears when one page is left.

## Files

```
sticker_core.py     pure geometry/image helpers (masks, offsets, packing)
sticker_inkex.py    inkex glue (bboxes, images, pages, per-page file writer)
sticker_trace.py    Trace Image            (+ .inx)
sticker_size.py     Equal Size             (+ .inx)
sticker_outline.py  Trace Composition      (+ .inx)
sticker_sheet.py    Sticker Sheet          (+ .inx)
tests/              43 unit + 35 end-to-end tests
install.sh          copies *.py/*.inx into ~/.config/inkscape/extensions/sticker_tools/
```

## Tests

```bash
python3 -m unittest discover -s tests -p 'test_core.py'
PYTHONPATH=/usr/share/inkscape/extensions \
  python3 -m unittest discover -s tests -p 'test_extensions.py'
```

## Diagnostics

- `~/.config/inkscape/extensions/sticker_tools/sticker_tools_last_run.txt` —
  pages, their rectangles and the visible objects on each (written per sheet run).
- `.../sticker_tools_size_last_run.txt` — what Equal Size measured and the
  factor it applied, sticker by sticker.
- `<document>_sticker_sheet_skipped.txt` — objects left in place (Mark layer or
  no measurable size).

## Traps worth remembering

- A new `.inx` only appears after **restarting Inkscape**, and its root
  namespace must be `http://www.inkscape.org/namespace/inkscape/extension`
  (a typo makes Inkscape ignore the file silently). A test guards this now.
- `sodipodi:namedview` is written with `.../DTD/sodipodi-0.dtd` by Inkscape;
  look it up by local name, not by a hard-coded namespace.
- Bounding boxes must come from the visible content: `Image.bounding_box()`
  ignores ancestor transforms and transparent padding, hence the helpers.
- A layer group's bounding box spans every page — never count groups when
  deciding whether a page is empty.
- Turned (90°) stickers are placed in document coordinates; a mistake there
  threw every turned sticker outside the pages.
- Hidden layers/objects do not count as page content (a hidden source-image
  layer used to keep empty pages alive).
- `--export-area=x0:y0:x1:y1` on the CLI returns empty images in this Inkscape
  build, and calling `inkscape` from inside Inkscape died with a `Gio::Error`.
  Trace Composition therefore renders with `rsvg-convert` (Inkscape CLI is only
  a fallback), keeps the document's own canvas and crops the page render, and
  inlines linked pictures (rsvg will not load `file:` links).

## Ideas not built yet

- Batch "trace a folder" of PNG/JPG into stickers.
- One PDF of all pages for printing.
- Cut sanity check (closed contours, duplicate lines, features smaller than
  the offset).
- Sticker from text (names/labels).
- Palette page as a library of designs.
- PNG preview of a sheet.
- Crease/fold lines (black = P0 in SkyCut).
- Common menu together with inkscape-skycut-d24 (same `<submenu name>` in the
  .inx files, no code changes).
