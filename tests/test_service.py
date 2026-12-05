"""Offline regression checks for packaged phone service."""
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "PhoneControl"))
import phone_service as module
from phone_frame import Frame
import numpy as np


def frame(rect=None, color=255):
    image = np.zeros((540, 256, 4), dtype=np.uint8)
    if rect:
        x0, y0, x1, y1 = rect
        image[y0:y1, x0:x1, :3] = color
    return Frame(256, 540, image.tobytes(), (8, 10, 248, 530))


class Window:
    def __init__(self):
        self.value = frame()
        self.ident = (3, 4, 5)
        self.restores = 0

    def identity(self):
        return self.ident

    def capture(self):
        return self.value

    def restore_if_minimized(self):
        self.restores += 1


class Bridge:
    opened = 0

    def __init__(self, *args):
        self.handle = None
        self.clicks = 0

    def __enter__(self):
        self.handle = 2
        Bridge.opened += 1
        return self

    def close(self):
        self.handle = None

    def barrier(self):
        return True

    def click(self):
        self.clicks += 1


class Pointer:
    target = None
    calls = 0

    def __init__(self, window, bridge):
        self.window = window

    def position(self, x, y, tolerance):
        Pointer.calls += 1
        Pointer.target = (x, y)
        current = self.window.capture()
        self.background = module.pixels(current)
        return SimpleNamespace(frame=current, position=(x, y))


class Reader:
    opened = 0
    regions = []

    def __enter__(self):
        Reader.opened += 1
        return self

    def __exit__(self, *args):
        pass

    def find(self, frame, label, region):
        Reader.regions.append(region)
        return [(region[0], region[1], region[0]+4, region[1]+4)]


class Tests(unittest.TestCase):
    def setUp(self):
        for name, value in (("PhoneWindow", Window), ("Bridge", Bridge),
                            ("Pointer", Pointer), ("LabelReader", Reader)):
            replacement = patch.object(module, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)
        self.service = module.PhoneService()
        self.addCleanup(self.service.__exit__, None, None, None)
        self.token = self.service.handle({"op": "frame"})["token"]

    def request(self, op="move", **args):
        return {"op": op, "token": self.token, "space": "pixels",
                "x": 100, "y": 200, **args}

    def test_image_token_and_warm_ocr(self):
        self.assertEqual(self.service.describe(self.service.reference)["size"], [240, 520])
        before = Reader.opened
        request = {"op": "find", "label": "abc", "token": self.token,
                   "region": [20, 30, 80, 90]}
        result = self.service.handle(request)
        self.assertEqual(result["matches"][0]["box"], [20, 30, 24, 34])
        self.assertEqual(Reader.regions[-1], (28, 40, 88, 100))
        self.service.handle(request)
        self.assertEqual(Reader.opened, before+1)
        self.service.handle({"op": "frame"})
        with self.assertRaises(ValueError):
            self.service.handle(request)

    def test_input_and_expiration(self):
        cases = [{"space": "pixels", "x": 100.2}, {"space": "pixels", "x": True},
                 {"space": "normalized", "x": float("nan")}, {"space": "1000", "y": 1001},
                 {"space": "window"}, {"token": "wrong"}]
        for extra in cases:
            with self.subTest(extra=extra):
                with self.assertRaises(ValueError):
                    self.service.handle(self.request(**extra))
        with self.assertRaises(ValueError):
            self.service.handle({"op": "click", "token": self.token})
        self.service.reference.created -= 121
        with self.assertRaises(ValueError):
            self.service.handle(self.request())
        self.assertIsNone(self.service.bridge)

    def test_preaction_changes_reject_before_serial(self):
        self.service.window.value = frame((99, 200, 116, 212))
        with self.assertRaisesRegex(RuntimeError, "target area"):
            self.service.handle(self.request("click"))
        self.assertIsNone(self.service.bridge)
        self.assertIsNone(self.service.reference)

    def test_window_replaced(self):
        self.service.window.ident = (30, 40, 50)
        with self.assertRaisesRegex(RuntimeError, "replaced"):
            self.service.handle(self.request())
        self.assertIsNone(self.service.bridge)

    def test_motion_failure_consumes_token_and_cannot_click(self):
        with patch.object(Pointer, "position", side_effect=RuntimeError("ambiguous")):
            with self.assertRaises(RuntimeError):
                self.service.handle(self.request("click"))
        self.assertEqual(self.service.bridge.clicks, 0)
        with self.assertRaises(ValueError):
            self.service.handle(self.request("click"))

    def test_move_confirms_and_reuses_connection(self):
        def cursor_position(*args):
            return [Pointer.target] if Pointer.target else []

        with patch.object(module, "difference_disks", side_effect=cursor_position):
            first = self.service.handle(self.request())
            self.assertEqual(first["target"], [100, 200])
            self.assertEqual(first["error_px"], 0)
            self.token = first["token"]
            bridge = self.service.bridge
            second = self.service.handle(self.request(x=125))
            self.assertIs(self.service.bridge, bridge)
            self.assertNotEqual(first["token"], second["token"])

    def test_click_once_and_changed_target_after_movement(self):
        original = Pointer.position

        def moved(pointer, x, y, tolerance):
            result = original(pointer, x, y, tolerance)
            self.service.window.value = frame((99, 200, 116, 212))
            return result

        with patch.object(Pointer, "position", moved):
            with self.assertRaisesRegex(RuntimeError, "target area"):
                self.service.handle(self.request("click"))
        self.assertEqual(self.service.bridge.clicks, 0)

    def test_click_ack_failure_reports_sent_without_retry(self):
        with patch.object(module, "difference_disks", return_value=[(108, 210)]), \
                patch.object(Bridge, "barrier", side_effect=OSError("disconnected")):
            result = self.service.handle(self.request("click"))
        self.assertTrue(result["click_sent"])
        self.assertIn("disconnected", result["post_action_error"])
        self.assertEqual(self.service.bridge.clicks, 1)
        self.assertIsNone(self.service.reference)
        with self.assertRaises(ValueError):
            self.service.handle(self.request("click"))

    def test_successful_click_and_settled_reference(self):
        with patch.object(module, "difference_disks", return_value=[(108, 210)]), \
                patch.object(module, "settled_after", return_value=(frame(), True)):
            result = self.service.handle(self.request("click"))
        self.assertTrue(result["screen_change_observed"])
        self.assertEqual(self.service.bridge.clicks, 1)
        self.assertNotEqual(result["token"], self.token)

    def test_png_encoding(self):
        image = self.service.reference.frame.crop(self.service.reference.view).png_bytes()
        self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_jsonl_error_recovery(self):
        incoming = io.BytesIO(b'bad\n{"op":"frame","id":"hello"}\n')
        outgoing = io.BytesIO()
        with patch.object(sys, "argv", ["phone_service"]), \
                patch.object(sys, "stdin", SimpleNamespace(buffer=incoming)), \
                patch.object(sys, "stdout", SimpleNamespace(buffer=outgoing)):
            module.main()
        bad, good = map(json.loads, outgoing.getvalue().splitlines())
        self.assertFalse(bad["ok"])
        self.assertTrue(good["ok"])
        self.assertEqual(good["id"], "hello")


if __name__ == "__main__":
    unittest.main()
