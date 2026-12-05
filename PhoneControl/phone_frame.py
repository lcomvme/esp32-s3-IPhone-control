"""Capture the AirPlay window without bringing it to the foreground.

Coordinates are physical pixels. All boxes are (left, top, right, bottom),
exclusive of right and bottom. The CLI accepts x,y,width,height for --roi.
"""

import argparse
import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass
import json
import os
from pathlib import Path
import statistics
import struct
import tempfile
import time
import zlib


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    bgra: bytes
    client: tuple

    def _box(self, box):
        x0, y0, x1, y1 = box
        if not (0 <= x0 < x1 <= self.width and 0 <= y0 < y1 <= self.height):
            raise ValueError(f"Box {box} outside frame {self.width}x{self.height}")
        return box

    def pixel(self, x, y):
        """Return the RGB triple at (x,y)."""
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise ValueError("Pixel outside frame")
        offset = (y * self.width + x) * 4
        b, g, r = self.bgra[offset:offset + 3]
        return r, g, b

    def crop(self, box):
        x0, y0, x1, y1 = self._box(box)
        width = x1 - x0
        rows = []
        stride = self.width * 4
        for y in range(y0, y1):
            start = y * stride + x0 * 4
            rows.append(self.bgra[start:start + width * 4])
        cx0, cy0, cx1, cy1 = self.client
        client = (max(cx0 - x0, 0), max(cy0 - y0, 0),
                  min(cx1, x1) - x0, min(cy1, y1) - y0)
        if client[0] >= client[2] or client[1] >= client[3]:
            client = (0, 0, 0, 0)
        return Frame(width, y1 - y0, b"".join(rows), client)

    def changed_fraction(self, other, box=None, step=8, threshold=15):
        """Sample a grid. Count pixels where any RGB channel differs by >threshold."""
        if (self.width, self.height) != (other.width, other.height):
            raise ValueError("Different frame sizes")
        if step <= 0 or not 0 <= threshold <= 255:
            raise ValueError("Invalid step or threshold")
        x0, y0, x1, y1 = self._box(box or self.client)
        a, b = self.bgra, other.bgra
        changed = 0
        width = self.width
        for y in range(y0, y1, step):
            for i in range((y * width + x0) * 4, (y * width + x1) * 4, step * 4):
                if (abs(a[i] - b[i]) > threshold or abs(a[i+1] - b[i+1]) > threshold
                        or abs(a[i+2] - b[i+2]) > threshold):
                    changed += 1
        return changed / (len(range(y0, y1, step)) * len(range(x0, x1, step)))

    def png_bytes(self):
        """Encode as RGB PNG. Discard GDI's undefined fourth channel."""
        rgb = bytearray(self.width * self.height * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = self.bgra[2::4], self.bgra[1::4], self.bgra[0::4]
        stride = self.width * 3
        scanlines = b"".join(b"\0" + rgb[i:i + stride] for i in range(0, len(rgb), stride))

        def chunk(tag, data):
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

        header = struct.pack(">2I5B", self.width, self.height, 8, 2, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                + chunk(b"IDAT", zlib.compress(scanlines, 1)) + chunk(b"IEND", b""))

    def save(self, path):
        """Write an RGB PNG atomically."""
        encoded = self.png_bytes()
        path = Path(path)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temp_path = Path(handle.name)
        try:
            temp_path.write_bytes(encoded)
            os.replace(temp_path, path)
        finally:
            temp_path.unlink(missing_ok=True)


class BitmapHeader(ctypes.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG),
        ("planes", wt.WORD), ("depth", wt.WORD), ("compression", wt.DWORD),
        ("image_size", wt.DWORD), ("xppm", wt.LONG), ("yppm", wt.LONG),
        ("colors", wt.DWORD), ("important", wt.DWORD),
    ]


def _function(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.argtypes = arguments
    function.restype = result
    return function


class PhoneWindow:
    def __init__(self, title="AirPlay Video Stream"):
        self.title = title
        user = ctypes.WinDLL("user32", use_last_error=True)
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        ptr, ptr_to = ctypes.c_void_p, ctypes.POINTER
        self._set_dpi = _function(user, "SetThreadDpiAwarenessContext", ptr, ptr)
        self._find = _function(user, "FindWindowExW", wt.HWND, wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR)
        self._owner = _function(user, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ptr_to(wt.DWORD))
        self._minimized = _function(user, "IsIconic", wt.BOOL, wt.HWND)
        self._show_async = _function(user, "ShowWindowAsync", wt.BOOL, wt.HWND, ctypes.c_int)
        self._rect = _function(user, "GetWindowRect", wt.BOOL, wt.HWND, ptr_to(wt.RECT))
        self._client = _function(user, "GetClientRect", wt.BOOL, wt.HWND, ptr_to(wt.RECT))
        self._screen = _function(user, "ClientToScreen", wt.BOOL, wt.HWND, ptr_to(wt.POINT))
        self._print = _function(user, "PrintWindow", wt.BOOL, wt.HWND, wt.HDC, wt.UINT)
        self._dc = _function(gdi, "CreateCompatibleDC", wt.HDC, wt.HDC)
        self._delete_dc = _function(gdi, "DeleteDC", wt.BOOL, wt.HDC)
        self._dib = _function(gdi, "CreateDIBSection", ptr, wt.HDC, ptr_to(BitmapHeader),
                              wt.UINT, ptr_to(ptr), wt.HANDLE, wt.DWORD)
        self._select = _function(gdi, "SelectObject", ptr, wt.HDC, ptr)
        self._delete = _function(gdi, "DeleteObject", wt.BOOL, ptr)
        self._flush = _function(gdi, "GdiFlush", wt.BOOL)

    def capture(self):
        old_dpi = self._set_dpi(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        if not old_dpi:
            raise OSError("Cannot select physical-pixel coordinates")
        try:
            return self._capture()
        finally:
            self._set_dpi(old_dpi)

    def _single_window(self):
        hwnd = self._find(None, None, None, self.title)
        if not hwnd:
            raise RuntimeError(f"Window missing: {self.title}")
        if self._find(None, hwnd, None, self.title):
            raise RuntimeError(f"Multiple windows named {self.title}")
        return hwnd

    def identity(self):
        hwnd = self._single_window()
        pid = wt.DWORD()
        tid = self._owner(hwnd, ctypes.byref(pid))
        if not tid:
            raise RuntimeError("The AirPlay window disappeared")
        return (hwnd, pid.value, tid)

    def restore_if_minimized(self):
        """Explicit preparation before an action. Capture never restores windows."""
        hwnd = self._single_window()
        if not self._minimized(hwnd):
            return False
        if not self._show_async(hwnd, 9):  # SW_RESTORE
            raise RuntimeError(f"Cannot restore window: {self.title}")
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if self._single_window() != hwnd:
                raise RuntimeError(f"Window changed while restoring: {self.title}")
            if not self._minimized(hwnd):
                return True
            time.sleep(0.025)
        raise RuntimeError(f"Window remained minimized: {self.title}")

    def _capture(self):
        hwnd = self._single_window()
        if self._minimized(hwnd):
            raise RuntimeError(f"Window minimized: {self.title}")
        ref = ctypes.byref
        outer, client, origin = wt.RECT(), wt.RECT(), wt.POINT()
        if not (self._rect(hwnd, ref(outer)) and self._client(hwnd, ref(client))
                and self._screen(hwnd, ref(origin))):
            raise ctypes.WinError(ctypes.get_last_error())
        w, h = outer.right - outer.left, outer.bottom - outer.top
        if w <= 0 or h <= 0 or w * h > 32000000:
            raise ValueError(f"Invalid window dimensions {w}x{h}")
        cx, cy = origin.x - outer.left, origin.y - outer.top
        area = (max(0, cx), max(0, cy), min(w, cx + client.right), min(h, cy + client.bottom))
        if min(area[2] - area[0], area[3] - area[1]) < 120:
            raise ValueError(f"AirPlay client area too small: {area}")
        header = BitmapHeader(size=ctypes.sizeof(BitmapHeader), width=w, height=-h, planes=1, depth=32)
        dc = self._dc(None)
        if not dc:
            raise ctypes.WinError(ctypes.get_last_error())
        dib = previous = None
        pixels = ctypes.c_void_p()
        try:
            dib = self._dib(dc, ref(header), 0, ref(pixels), None, 0)
            if not dib:
                raise ctypes.WinError(ctypes.get_last_error())
            previous = self._select(dc, dib)
            if not previous:
                raise ctypes.WinError(ctypes.get_last_error())
            if not self._print(hwnd, dc, 2) or not self._flush():
                raise RuntimeError(f"Window capture failed: {self.title}")
            return Frame(w, h, ctypes.string_at(pixels, w * h * 4), area)
        finally:
            if previous:
                self._select(dc, previous)
            if dib:
                self._delete(dib)
            self._delete_dc(dc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--roi", help="x,y,width,height in whole-window pixels")
    parser.add_argument("--bench", type=int, default=1, help="number of captures to time")
    opts = parser.parse_args()
    if opts.bench < 1:
        parser.error("--bench must be positive")
    if opts.roi:
        try:
            x, y, w, h = map(int, opts.roi.split(","))
        except ValueError:
            parser.error("--roi requires x,y,width,height")
    window = PhoneWindow()
    samples = []
    for _ in range(opts.bench):
        start = time.perf_counter()
        frame = window.capture()
        samples.append((time.perf_counter() - start) * 1000)
    if opts.roi:
        frame = frame.crop((x, y, x+w, y+h))
    encode_ms = None
    if opts.out:
        start = time.perf_counter()
        frame.save(opts.out)
        encode_ms = round((time.perf_counter() - start) * 1000, 1)
    print(json.dumps(dict(width=frame.width, height=frame.height, client=frame.client,
                          samples=len(samples), median_capture_ms=round(statistics.median(samples), 1),
                          png_write_ms=encode_ms)))


if __name__ == "__main__":
    main()
