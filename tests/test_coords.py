"""Geometry regressions runnable without Windows or the phone."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "PhoneControl"))
from phone_coords import box_from_window, to_window, viewport


class CoordinateTests(unittest.TestCase):
    def test_pixel_and_normalized_points_return_to_window(self):
        view = (8, 31, 508, 1112)
        for window_point in ((8, 31), (507, 1111), (257, 127), (109, 603)):
            x, y = window_point
            crop_x, crop_y = x-view[0], y-view[1]
            self.assertEqual(to_window(view, crop_x, crop_y, "pixels"), window_point)
            nx = crop_x / (view[2]-view[0]-1)
            ny = crop_y / (view[3]-view[1]-1)
            self.assertEqual(to_window(view, nx, ny), window_point)
            self.assertEqual(to_window(view, nx*1000, ny*1000, "1000"), window_point)

    def test_label_box_retains_exclusive_edges(self):
        view = (8, 31, 508, 1112)
        self.assertEqual(box_from_window(view, (237, 117, 278, 137)),
                         (229, 86, 270, 106))
        self.assertEqual(box_from_window(view, view, "normalized"), (0, 0, 1, 1))
        self.assertEqual(box_from_window(view, view, "1000"), (0, 0, 1000, 1000))
        with self.assertRaises(ValueError):
            box_from_window(view, (0, 0, 20, 40))

    def test_letterbox_and_explicit_rotation(self):
        square = SimpleNamespace(width=1240, height=1240, client=(20, 30, 1220, 1230))
        self.assertEqual(viewport(square, "portrait"), (343, 30, 897, 1230))
        self.assertEqual(viewport(square, "landscape"), (20, 353, 1220, 907))
        with self.assertRaises(ValueError):
            viewport(square)
        portrait = SimpleNamespace(width=1090, height=2370, client=(3, 5, 1083, 2345))
        self.assertEqual(viewport(portrait), portrait.client)
        landscape = SimpleNamespace(width=2350, height=1120, client=(8, 31, 2348, 1111))
        self.assertEqual(viewport(landscape), landscape.client)

    def test_invalid_coordinates_are_rejected(self):
        view = (8, 31, 508, 1112)
        for invalid in (True, float("nan"), float("inf"), -0.001, 1.001, "0"):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                to_window(view, invalid, 0)
        for x, y in ((500, 0), (0, 1081), (1.5, 2), (False, 0)):
            with self.subTest(x=x, y=y), self.assertRaises(ValueError):
                to_window(view, x, y, "pixels")


if __name__ == "__main__":
    unittest.main()
