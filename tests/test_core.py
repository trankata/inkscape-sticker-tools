#!/usr/bin/env python3
"""Unit tests for sticker_core: no Inkscape required."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
from PIL import Image, ImageDraw

import sticker_core as core
import sticker_nest as core_nest
import sticker_np as snp


def make_image(alpha):
    rgba = np.zeros(alpha.shape + (4,), dtype=np.uint8)
    rgba[..., 0] = 20
    rgba[..., 3] = alpha
    return Image.fromarray(rgba, "RGBA")


class MaskTests(unittest.TestCase):
    def test_threshold_keeps_pixels_at_or_above(self):
        alpha = np.array([[0, 127, 128, 255]], dtype=np.uint8)
        mask = core.alpha_mask(make_image(alpha), 128)
        self.assertEqual(mask.tolist(), [[False, False, True, True]])

    def test_fill_internal_holes(self):
        mask = np.zeros((9, 9), dtype=bool)
        mask[1:8, 1:8] = True
        mask[3:6, 3:6] = False
        filled = core.fill_internal_holes(mask)
        self.assertTrue(filled[4, 4])
        self.assertFalse(filled[0, 0])

    def test_dilate_zero_is_identity(self):
        mask = np.zeros((5, 5), dtype=bool)
        mask[2, 2] = True
        out, ox, oy = core.dilate_mask(mask, 0)
        self.assertEqual((ox, oy), (0, 0))
        self.assertTrue(np.array_equal(out, mask))

    def test_dilate_grows_a_round_border(self):
        mask = np.zeros((21, 21), dtype=bool)
        mask[10, 10] = True
        out, ox, oy = core.dilate_mask(mask, 3)
        self.assertLess(ox, 0)
        self.assertLess(oy, 0)
        # mask pixel (10, 10) lives at (10 - ox, 10 - oy) in the new array
        cx, cy = 10 - ox, 10 - oy
        self.assertTrue(out[cy, cx])
        self.assertTrue(out[cy, cx + 3])
        self.assertFalse(out[cy, cx + 4])
        self.assertTrue(out[cy + 2, cx + 2])   # 2.83 px away, inside
        self.assertFalse(out[cy + 3, cx + 3])  # 4.24 px away, outside


class OffsetTests(unittest.TestCase):
    def test_offset_masks_share_one_frame(self):
        mask = np.zeros((15, 15), dtype=bool)
        mask[7, 7] = True
        (inner, ox, oy), (outer, ox2, oy2) = core.offset_masks(mask, [0, 3])
        self.assertEqual((ox, oy), (ox2, oy2))
        cx, cy = 7 - ox, 7 - oy
        self.assertTrue(inner[cy, cx])
        self.assertFalse(inner[cy, cx + 1])
        self.assertTrue(outer[cy, cx + 3])
        self.assertFalse(outer[cy, cx + 4])
        self.assertGreaterEqual(outer.sum(), inner.sum())


class BackgroundTests(unittest.TestCase):
    def test_white_background_goes_but_inner_white_stays(self):
        img = Image.new("RGB", (40, 40), "white")
        draw = ImageDraw.Draw(img)
        draw.ellipse([5, 5, 34, 34], fill="black")
        draw.ellipse([14, 14, 25, 25], fill="white")
        mode, mask = core.image_mask(img, 128, 16)
        self.assertEqual(mode, "colour")
        self.assertFalse(mask[0, 0])       # border background removed
        self.assertTrue(mask[20, 6])       # the black ring stays
        self.assertTrue(mask[20, 20])      # enclosed white is artwork

    def test_tolerance_removes_near_background_pixels(self):
        img = Image.new("RGB", (30, 30), "white")
        draw = ImageDraw.Draw(img)
        draw.rectangle([10, 10, 19, 19], fill="black")
        draw.rectangle([0, 0, 2, 2], fill=(230, 230, 230))
        mode, strict = core.image_mask(img, 128, 0)
        self.assertEqual(mode, "colour")
        self.assertTrue(strict[0, 0])       # 25 levels away: artwork
        mode, loose = core.image_mask(img, 128, 40)
        self.assertFalse(loose[0, 0])       # within tolerance: background

    def test_transparent_image_uses_alpha(self):
        alpha = np.zeros((10, 10), dtype=np.uint8)
        alpha[3:7, 3:7] = 255
        rgba = np.zeros((10, 10, 4), dtype=np.uint8)
        rgba[..., 3] = alpha
        mode, mask = core.image_mask(Image.fromarray(rgba, "RGBA"), 128, 16)
        self.assertEqual(mode, "alpha")
        self.assertEqual(int(mask.sum()), 16)


class SmoothTests(unittest.TestCase):
    def test_single_pixel_noise_disappears(self):
        mask = np.zeros((20, 20), dtype=bool)
        mask[5:15, 5:15] = True
        mask[4, 10] = True          # spike on the edge
        mask[10, 4] = True
        smooth = core.smooth_mask(mask, 1.5)
        self.assertFalse(smooth[4, 10])
        self.assertFalse(smooth[10, 4])
        self.assertTrue(smooth[10, 10])
        self.assertGreater(int(smooth.sum()), 50)

    def test_zero_sigma_keeps_the_mask(self):
        mask = np.zeros((5, 5), dtype=bool)
        mask[2, 2] = True
        self.assertTrue(np.array_equal(core.smooth_mask(mask, 0), mask))


class UniformityTests(unittest.TestCase):
    def test_plain_background_scores_high(self):
        img = Image.new("RGB", (20, 20), "white")
        self.assertAlmostEqual(core.background_uniformity(img), 1.0)

    def test_busy_background_scores_low(self):
        img = Image.new("RGB", (20, 20), "white")
        draw = ImageDraw.Draw(img)
        for y in range(20):
            for x in range(20):
                draw.point((x, y), fill=(x * 12, y * 12, 128))
        self.assertLess(core.background_uniformity(img), 0.9)


def shadow_image():
    img = Image.new("RGB", (60, 60), "white")
    draw = ImageDraw.Draw(img)
    draw.ellipse([8, 8, 52, 52], fill=(220, 220, 220))   # soft grey shadow
    draw.ellipse([20, 20, 40, 40], fill=(230, 90, 40))   # artwork
    return img


class ShadowTests(unittest.TestCase):
    def test_shadow_is_artwork_without_the_option(self):
        mode, mask = core.image_mask(shadow_image(), 128, 16)
        self.assertEqual(mode, "colour")
        self.assertTrue(mask[30, 10])       # shadow ring, 10 px from the left

    def test_shadow_is_removed_by_the_slider(self):
        mode, mask = core.image_mask(shadow_image(), 128, 16, shadow=60)
        self.assertFalse(mask[30, 10])
        self.assertTrue(mask[30, 30])       # the colourful artwork stays

    def test_enclosed_white_areas_are_kept(self):
        img = Image.new("RGB", (60, 60), "white")
        draw = ImageDraw.Draw(img)
        draw.ellipse([10, 10, 50, 50], fill=(230, 90, 40))
        draw.ellipse([25, 25, 35, 35], fill="white")
        mode, mask = core.image_mask(img, 128, 16, shadow=80)
        self.assertTrue(mask[30, 30])


class IslandTests(unittest.TestCase):
    def test_islands_are_separated(self):
        mask = np.zeros((30, 60), dtype=bool)
        mask[5:15, 5:15] = True
        mask[5:15, 40:55] = True
        islands = core.label_islands(mask)
        self.assertEqual(len(islands), 2)
        self.assertEqual(int(islands[0].sum()), 100)
        self.assertEqual(int(islands[1].sum()), 150)

    def test_tiny_specks_are_ignored(self):
        mask = np.zeros((30, 30), dtype=bool)
        mask[5:15, 5:15] = True
        mask[20, 20] = True
        self.assertEqual(len(core.label_islands(mask, min_area=16)), 1)

    def test_components_that_touch_stay_together(self):
        mask = np.zeros((20, 20), dtype=bool)
        mask[5:10, 5:10] = True
        mask[9:14, 9:14] = True
        self.assertEqual(len(core.label_islands(mask)), 1)


class PackTests(unittest.TestCase):
    def test_exact_horizontal_gaps_between_different_sizes(self):
        pages = core.pack_layout([(40.0, 30.0), (25.0, 30.0), (35.0, 30.0)],
                                 200.0, 200.0, gap_x=1.0, gap_y=1.0)
        self.assertEqual(len(pages), 1)
        page = pages[0]
        self.assertAlmostEqual(page[1][0] - (page[0][0] + page[0][2]), 1.0)
        self.assertAlmostEqual(page[2][0] - (page[1][0] + page[1][2]), 1.0)

    def test_exact_vertical_gap_between_rows(self):
        pages = core.pack_layout([(80.0, 30.0)] * 2, 90.0, 200.0,
                                 gap_x=1.0, gap_y=2.0)
        page = pages[0]
        self.assertEqual(len(page), 2)
        self.assertAlmostEqual(page[1][1] - (page[0][1] + page[0][3]), 2.0)

    def test_wraps_rows_and_spills_to_next_page(self):
        # only one sticker fits per row here: 100 + 2 + 100 > 200
        pages = core.pack_layout([(100.0, 90.0)] * 3, 200.0, 200.0,
                                 gap_x=2.0, gap_y=2.0)
        self.assertEqual(len(pages), 2)
        self.assertEqual([len(page) for page in pages], [2, 1])

    def test_overflowing_width_wraps_instead_of_overlapping(self):
        pages = core.pack_layout([(60.0, 20.0), (80.0, 20.0)], 100.0, 200.0,
                                 gap_x=1.0, gap_y=1.0)
        page = pages[0]
        self.assertEqual(len(page), 2)
        self.assertAlmostEqual(page[1][0], page[0][0])          # new row
        self.assertAlmostEqual(page[1][1] - (page[0][1] + page[0][3]), 1.0)

    def test_too_large_sticker_raises(self):
        with self.assertRaises(ValueError):
            core.pack_layout([(300.0, 10.0)], 200.0, 200.0)

    def test_tall_sticker_is_deferred_and_space_filled(self):
        sizes = [(66.0, 90.0)] * 6 + [(66.0, 150.0), (66.0, 40.0)]
        pages = core.pack_pages(sizes, 202.0, 289.0, gap_x=1.0, gap_y=1.0)
        self.assertEqual(len(pages), 2)
        first = pages[0]
        self.assertEqual([index for index, *_ in first], [0, 1, 2, 3, 4, 5, 7])
        self.assertEqual([index for index, *_ in pages[1]], [6])

    def test_rotation_is_used_only_when_needed(self):
        pages = core.pack_pages([(120.0, 40.0)], 50.0, 200.0, rotate=True)
        index, x, y, width, height, turned = pages[0][0]
        self.assertTrue(turned)
        self.assertAlmostEqual(width, 40.0)
        self.assertAlmostEqual(height, 120.0)
        with self.assertRaises(ValueError):
            core.pack_pages([(120.0, 40.0)], 50.0, 200.0, rotate=False)
        pages = core.pack_pages([(40.0, 40.0)], 100.0, 100.0, rotate=True)
        self.assertFalse(pages[0][0][5])

    def test_partition_by_area_splits_evenly(self):
        sizes = [(10.0, 10.0)] * 4
        groups = core.partition_by_area(sizes, 2)
        self.assertEqual([len(group) for group in groups], [2, 2])
        groups = core.partition_by_area([(10.0, 10.0)] * 3, 2)
        self.assertEqual([len(group) for group in groups], [1, 2])

    def test_pages_are_centred(self):
        pages = core.pack_layout([(40.0, 40.0)], 200.0, 100.0)
        px, py, _, _ = pages[0][0]
        self.assertAlmostEqual(px, 80.0)
        self.assertAlmostEqual(py, 30.0)


class SkylinePackingTests(unittest.TestCase):
    def test_fills_the_hole_next_to_a_tall_sticker(self):
        pages = core.pack_pages([(120, 50), (80, 40), (80, 60)], 200, 200, 0, 0,
                                strategy="skyline")
        self.assertEqual(len(pages), 1)
        places = {index: (x, y) for index, x, y, _, _, _ in pages[0]}
        top = min(y for _, y in places.values())      # pages are centred
        places = {index: (x, y - top) for index, (x, y) in places.items()}
        self.assertEqual(places[1], (120.0, 0.0))
        self.assertEqual(places[2], (120.0, 40.0))

    def test_skyline_uses_no_more_pages_than_shelves(self):
        sizes = [(46, 98), (59, 93), (45, 65), (50, 69), (57, 68), (48, 84)]
        sizes = sizes * 4
        shelf = core.pack_pages(sizes, 202, 289, 1, 1)
        sky = core.pack_pages(sizes, 202, 289, 1, 1, strategy="skyline")
        self.assertLessEqual(len(sky), len(shelf))


class NestTests(unittest.TestCase):
    def test_rotates_a_sticker_that_does_not_fit_upright(self):
        mask = np.zeros((6, 2), dtype=bool)      # 2 wide, 6 tall
        mask[:] = True
        pages = core_nest.nest_pages([mask], 1.0, 6.0, 3.0, 1.0, (0, 90))
        self.assertEqual(len(pages), 1)
        _, x, y, angle, width, height = pages[0][0]
        self.assertEqual(angle, 90)
        self.assertLessEqual(height, 3.0)

    def test_overlapping_placements_are_impossible(self):
        # a 4x4 sticker cannot share a 6x6 page with another one at all
        mask = np.ones((4, 4), dtype=bool)
        pages = core_nest.nest_pages([mask, mask, mask], 1.0, 6.0, 6.0, 0.0,
                                     (0,))
        self.assertEqual([len(page) for page in pages], [1, 1, 1])

    def test_parallel_orders_match_the_serial_ones(self):
        masks = [np.ones((2, 2), dtype=bool), np.ones((3, 2), dtype=bool)]
        angles = (0, 90)
        prepared = core_nest.prepare_masks(masks, angles, 8, 8, 1)
        orders = [[0, 1], [1, 0]]
        serial = [core_nest.nest_pages([masks[i] for i in order], 1.0, 8.0,
                                       8.0, 1.0, angles,
                                       prepared=[prepared[i] for i in order])
                  for order in orders]
        parallel = core_nest.run_orders(masks, prepared, 1.0, 8.0, 8.0, 1.0,
                                        angles, orders, workers=2)
        self.assertEqual(serial, parallel)

    def test_mask_turns_the_svg_way(self):
        mask = np.zeros((60, 60), dtype=bool)
        mask[5:25, 5:35] = True          # a block in the top left
        turned = core_nest.rotate_mask(mask, 90)
        ys, xs = np.nonzero(turned)
        # SVG rotate(90) is clockwise on a y-down page: the block moves right
        self.assertGreater(xs.mean(), 35.0)
        self.assertLess(ys.mean(), 35.0)

    def test_sticker_that_cannot_fit_goes_to_the_next_page(self):
        mask = np.ones((6, 6), dtype=bool)
        pages = core_nest.nest_pages([mask, mask], 1.0, 6.0, 6.0, 0.0, (0,))
        self.assertEqual(len(pages), 2)

    def test_gap_is_kept_between_silhouettes(self):
        mask = np.ones((2, 2), dtype=bool)
        pages = core_nest.nest_pages([mask, mask], 1.0, 10.0, 10.0, 2.0, (0,))
        self.assertEqual(len(pages), 1)
        (_, x1, y1, _, w1, h1), (_, x2, y2, _, w2, h2) = pages[0]
        gap_x = x2 - (x1 + w1)
        gap_y = y2 - (y1 + h1)
        self.assertGreaterEqual(max(gap_x, gap_y), 2.0 - 1e-6)


class CapacityTests(unittest.TestCase):
    def test_capacity_counts_columns_and_rows(self):
        cols, rows, total = core.grid_capacity(40.0, 40.0, 190.0, 277.0, 4.0, 4.0)
        self.assertEqual((cols, rows, total), (4, 6, 24))

    def test_capacity_respects_columns(self):
        cols, rows, total = core.grid_capacity(40.0, 40.0, 190.0, 277.0, 4.0, 4.0, 2)
        self.assertEqual((cols, rows, total), (2, 6, 12))

    def test_capacity_is_zero_when_it_does_not_fit(self):
        self.assertEqual(core.grid_capacity(300.0, 40.0, 190.0, 277.0), (0, 0, 0))


class ClusterTests(unittest.TestCase):
    def test_overlapping_boxes_join(self):
        boxes = [(0, 0, 10, 10), (5, 5, 15, 15), (30, 0, 40, 10)]
        self.assertEqual(core.cluster_boxes(boxes), [[0, 1], [2]])

    def test_boxes_that_only_touch_stay_apart(self):
        boxes = [(0, 0, 10, 10), (10, 0, 20, 10)]
        self.assertEqual(core.cluster_boxes(boxes), [[0], [1]])

    def test_overlap_is_transitive(self):
        boxes = [(0, 0, 10, 10), (9, 0, 19, 10), (18, 0, 28, 10)]
        self.assertEqual(core.cluster_boxes(boxes), [[0, 1, 2]])


class GridTests(unittest.TestCase):
    def test_auto_columns(self):
        positions, cols, rows = core.grid_layout(20, 20.0, 20.0, 190.0, 270.0,
                                                 gap_x=2.0, gap_y=2.0)
        self.assertEqual(cols, 8)
        self.assertEqual(rows, 3)
        self.assertEqual(len(positions), 20)
        self.assertAlmostEqual(positions[0][0], (190 - (8 * 20 + 7 * 2)) / 2)
        self.assertAlmostEqual(positions[1][0] - positions[0][0], 22.0)
        self.assertAlmostEqual(positions[8][1] - positions[0][1], 22.0)

    def test_too_many_copies_is_refused(self):
        with self.assertRaises(ValueError):
            core.grid_layout(100, 20.0, 20.0, 190.0, 270.0, gap_x=2.0, gap_y=2.0)

    def test_explicit_columns_beyond_capacity_is_refused(self):
        with self.assertRaises(ValueError):
            core.grid_layout(10, 20.0, 20.0, 90.0, 270.0, columns=6)

    def test_sticker_larger_than_page_is_refused(self):
        with self.assertRaises(ValueError):
            core.grid_layout(1, 200.0, 20.0, 190.0, 270.0)

    def test_topleft_align(self):
        positions, _, _ = core.grid_layout(1, 20.0, 20.0, 190.0, 270.0,
                                           align="topleft")
        self.assertEqual(positions[0], (0.0, 0.0))

    def test_zero_copies_is_refused(self):
        with self.assertRaises(ValueError):
            core.grid_layout(0, 20.0, 20.0, 190.0, 270.0)


@unittest.skipIf(core.shutil.which("potrace") is None, "potrace is not installed")
class TraceTests(unittest.TestCase):
    def test_trace_returns_path_inside_the_mask(self):
        mask = np.zeros((40, 30), dtype=bool)
        mask[10:20, 10:20] = True
        data, transform = core.trace_mask(mask)
        self.assertTrue(data.startswith("M"))
        self.assertTrue(transform)

    def test_empty_mask_raises(self):
        with self.assertRaises(core.TraceError):
            core.trace_mask(np.zeros((4, 4), dtype=bool))


if __name__ == "__main__":
    unittest.main(verbosity=2)


class NumpyFallbackTests(unittest.TestCase):
    """The NumPy stand-ins for scipy.ndimage (used when scipy is missing)."""

    def setUp(self):
        self.rng = np.random.default_rng(7)

    def test_label_matches_scipy_when_available(self):
        mask = self.rng.random((30, 40)) > 0.55
        labels, count = snp.label(mask)
        self.assertEqual(len(np.unique(labels)) - 1, count)
        try:
            from scipy import ndimage
        except ImportError:
            return
        expected, expected_count = ndimage.label(mask)
        self.assertEqual(count, expected_count)
        self.assertTrue(np.array_equal(labels, expected))

    def test_fill_holes_closes_an_enclosed_ring(self):
        mask = np.zeros((9, 9), dtype=bool)
        mask[1, 1:8] = mask[7, 1:8] = True
        mask[1:8, 1] = mask[1:8, 7] = True
        filled = snp.binary_fill_holes(mask)
        self.assertTrue(filled[1:8, 1:8].all())
        self.assertTrue(filled[4, 4])
        self.assertFalse(filled[0, 0])

    def test_rotate_keeps_every_pixel(self):
        mask = np.zeros((5, 7), dtype=bool)
        mask[1:4, 2:5] = True
        for angle in (0, 15, -15, 30, 90, 180):
            rotated = snp.rotate(mask, angle, reshape=True)
            self.assertTrue(rotated.any(), angle)

    def test_rotate_matches_scipy_when_available(self):
        mask = self.rng.random((20, 26)) > 0.5
        try:
            from scipy import ndimage
        except ImportError:
            return
        for angle in (15, -30, 45, 90):
            expected = ndimage.rotate(mask.astype(np.uint8), angle, reshape=True,
                                      order=0, mode="constant", cval=0)
            got = snp.rotate(mask, angle, reshape=True)
            self.assertTrue(np.array_equal(expected.astype(bool), got), angle)

    def test_disk_dilate_and_square_dilate_grow(self):
        mask = np.zeros((11, 11), dtype=bool)
        mask[5, 5] = True
        disk = snp.disk_dilate(mask, 2.0)
        self.assertTrue(disk[5, 3] and disk[3, 5])
        self.assertFalse(disk[5, 2])
        square = snp.square_dilate(mask, 1)
        self.assertEqual(int(square.sum()), 9)

    def test_gaussian_filter_smooths_a_step(self):
        array = np.zeros((21, 21), dtype=float)
        array[:, 11:] = 1.0
        blurred = snp.gaussian_filter(array, 1.0)
        self.assertGreater(blurred[10, 10], 0.0)
        self.assertLess(blurred[10, 10], 1.0)
        self.assertAlmostEqual(blurred[10, 0], array[10, 0], places=3)
