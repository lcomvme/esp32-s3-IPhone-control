"""Persistent local iPhone control over UTF-8 JSON lines on stdin/stdout."""

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import secrets
import sys
import time

import numpy as np

from phone_control import settled_after
from phone_coords import box_from_window, to_window, viewport
from phone_frame import PhoneWindow
from phone_labels import LabelReader
from phone_pointer import Pointer, difference_disks, pixels, same_geometry
from phone_serial import Bridge


@dataclass
class Reference:
    token: str
    created: float
    identity: tuple
    frame: object
    view: tuple


def verify_screen(reference, current, target):
    """Check both the whole viewport and the neighborhood of the requested point."""
    same_geometry(reference.frame, current)
    left, top, right, bottom = reference.view
    before = pixels(reference.frame)
    delta = np.max(np.abs(np.subtract(before[..., :3], pixels(current)[..., :3],
                                      dtype=np.int16)), axis=2)
    changed = delta > 25
    # A pointer appearing, fading, or moving can leave two circular components.
    # Only mask components the existing pointer detector recognizes.
    circles = difference_disks(before, current)
    if len(circles) <= 2:
        radius = math.ceil(min(right-left, bottom-top) * .032)
        for x, y in circles:
            x0, x1 = max(left, int(x-radius)), min(right, int(x+radius+1))
            y0, y1 = max(top, int(y-radius)), min(bottom, int(y+radius+1))
            yy, xx = np.ogrid[y0:y1, x0:x1]
            changed[y0:y1, x0:x1] &= (xx-x)**2 + (yy-y)**2 > radius**2
    # The clock can advance while the page remains usable.
    w, h = right-left, bottom-top
    clock = (left + int(w*.02), top + int(h*.015),
             left + int(w*.26), top + int(h*.07))
    x, y = target
    if not (clock[0] <= x < clock[2] and clock[1] <= y < clock[3]):
        changed[clock[1]:clock[3], clock[0]:clock[2]] = False
    if changed[top:bottom, left:right].mean() > .02:
        raise RuntimeError("The phone screen changed. Capture a fresh frame.")
    margin = max(24, round(min(w,h) * .065))
    local = changed[max(top,y-margin):min(bottom,y+margin+1),
                    max(left,x-margin):min(right,x+margin+1)]
    if local.mean() > .008:
        raise RuntimeError("The target area changed. Capture a fresh frame.")


class GuardedWindow:
    """Bind all pointer observations to the window used for the reference."""
    def __init__(self, service, reference):
        self.service = service
        self.reference = reference

    def capture(self):
        frame, identity = self.service.capture()
        if identity != self.reference.identity:
            raise RuntimeError("The AirPlay window was replaced. Capture a fresh frame.")
        same_geometry(self.reference.frame, frame)
        return frame


class PhoneService:
    def __init__(self, port="COM6", orientation="auto", ttl=120):
        if not math.isfinite(ttl) or ttl <= 0:
            raise ValueError("Token lifetime must be positive and finite")
        if orientation not in ("auto", "portrait", "landscape"):
            raise ValueError("Invalid orientation")
        self.port = port
        self.orientation = orientation
        self.ttl = ttl
        self.window = PhoneWindow()
        self.reference = None
        self.reader = None
        self.bridge = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            if self.bridge is not None:
                self.bridge.close()
        finally:
            self.bridge = None
            if self.reader is not None:
                self.reader.__exit__(*exc)
                self.reader = None
            self.reference = None

    def capture(self):
        identity = self.window.identity()
        frame = self.window.capture()
        if identity != self.window.identity():
            raise RuntimeError("The AirPlay window changed during capture")
        return frame, identity

    def new_reference(self, frame=None, identity=None):
        self.reference = None
        if frame is None:
            self.window.restore_if_minimized()
            frame, identity = self.capture()
        self.reference = Reference(secrets.token_urlsafe(18), time.monotonic(),
                                   identity, frame, viewport(frame, self.orientation))
        return self.reference

    def get_reference(self, token):
        reference = self.reference
        if (not isinstance(token, str) or reference is None or token != reference.token
                or time.monotonic() - reference.created > self.ttl):
            raise ValueError("Invalid, consumed, or expired frame token. Capture a fresh frame.")
        return reference

    @staticmethod
    def describe(reference):
        l, t, r, b = reference.view
        return {"token": reference.token, "size": [r-l, b-t]}

    def find(self, request):
        label = request.get("label")
        if not isinstance(label, str) or not label.strip():
            raise ValueError("A non-empty label is required")
        reference = (self.get_reference(request["token"]) if "token" in request
                     else self.new_reference())
        l, t, r, b = reference.view
        region = reference.view
        if "region" in request:
            box = request["region"]
            if (not isinstance(box, (list, tuple)) or len(box) != 4
                    or any(type(v) is not int for v in box)
                    or not (0 <= box[0] < box[2] <= r-l and 0 <= box[1] < box[3] <= b-t)):
                raise ValueError("region must be an exclusive pixel box inside the phone image")
            region = (l+box[0], t+box[1], l+box[2], t+box[3])
        if self.reader is None:
            self.reader = LabelReader().__enter__()
        try:
            boxes = self.reader.find(reference.frame, label, region)
        except Exception:
            self.reader.__exit__(None, None, None)
            self.reader = None
            raise
        matches = []
        for raw in boxes:
            box = box_from_window(reference.view, raw)
            # Centers designate pixels; the right and bottom box edges are exclusive.
            cx, cy = (box[0]+box[2]-1)/2, (box[1]+box[3]-1)/2
            matches.append({"box": list(box), "center_normalized": [cx/(r-l-1), cy/(b-t-1)]})
        return {**self.describe(reference), "matches": matches}

    def act(self, request):
        reference = self.get_reference(request.get("token"))
        target = to_window(reference.view, request["x"], request["y"], request["space"])
        # Consume before any device operation so replaying a request cannot click twice.
        self.reference = None
        window = GuardedWindow(self, reference)
        verify_screen(reference, window.capture(), target)
        if self.bridge is None or self.bridge.handle is None:
            self.bridge = Bridge(self.port).__enter__()
        pointer = Pointer(window, self.bridge)
        tolerance = 4
        observation = pointer.position(*target, tolerance=tolerance)
        current = window.capture()
        verify_screen(reference, current, target)
        points = difference_disks(pointer.background, current)
        if len([p for p in points if math.dist(p, target) <= tolerance]) != 1:
            raise RuntimeError("Final pointer position is ambiguous. Capture a fresh frame.")
        l, t, _, _ = reference.view
        result = {"target": [target[0]-l, target[1]-t],
                  "position": [observation.position[0]-l, observation.position[1]-t],
                  "error_px": round(math.dist(observation.position, target), 2)}
        if request["op"] == "click":
            try:
                self.bridge.click()
            except Exception as exc:
                raise RuntimeError("Click transmission failed and its outcome is unknown. "
                                   "Inspect a fresh frame before another action.") from exc
            result["click_sent"] = True
            try:
                self.bridge.barrier()
                current, result["screen_change_observed"] = settled_after(window, current)
            except Exception as exc:
                # The click has been dispatched. Report that explicitly even if
                # Bluetooth or AirPlay fails while observing its result.
                result["post_action_error"] = str(exc)
                return result
        reference = self.new_reference(current, reference.identity)
        return {**result, **self.describe(reference)}

    def handle(self, request):
        if not isinstance(request, dict):
            raise ValueError("Request must be a JSON object")
        allowed = {
            "frame": {"op", "id", "path"},
            "find": {"op", "id", "label", "token", "region"},
            "move": {"op", "id", "token", "space", "x", "y"},
            "click": {"op", "id", "token", "space", "x", "y"},
        }
        operation = request.get("op")
        if not isinstance(operation, str) or operation not in allowed:
            raise ValueError("op must be frame, find, move, or click")
        if set(request) - allowed[operation]:
            raise ValueError("Unexpected request fields")
        if operation == "frame":
            path = request.get("path")
            if path is not None and (not isinstance(path, str) or not path.strip()):
                raise ValueError("path must be a non-empty file path")
            reference = self.new_reference()
            if path is not None:
                reference.frame.crop(reference.view).save(Path(path))
            return self.describe(reference)
        if operation == "find":
            return self.find(request)
        if {"token", "space", "x", "y"} - request.keys():
            raise ValueError("Actions require token, space, x, and y")
        return self.act(request)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog='Requests: {"op":"frame","path":"phone.png"}; '
               '{"op":"find","label":"Settings","token":"..."}; '
               '{"op":"click","token":"...","space":"normalized","x":0.5,"y":0.5}. '
               'Coordinate spaces are pixels, normalized (0..1), or 1000 (0..1000). '
               'Actions consume the token. One JSON response per input line. '
               'Optional id is echoed. Errors do not retry actions.')
    parser.add_argument("--port", default="COM6")
    parser.add_argument("--orientation", choices=("auto", "portrait", "landscape"), default="auto")
    parser.add_argument("--ttl", type=float, default=120, help="frame token lifetime in seconds")
    options = vars(parser.parse_args())
    with PhoneService(**options) as service:
        for line in sys.stdin.buffer:
            request = None
            start = time.perf_counter()
            try:
                request = json.loads(line)
                result = {"ok": True, **service.handle(request)}
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}
            if isinstance(request, dict) and "id" in request:
                result["id"] = request["id"]
            result["elapsed_ms"] = round((time.perf_counter()-start)*1000)
            sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
