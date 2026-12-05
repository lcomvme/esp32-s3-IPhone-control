"""Locate labels in phone_frame.Frame using the local Windows OCR worker."""

import json
from pathlib import Path
from queue import Empty, Queue
import struct
import subprocess
import tempfile
from threading import Thread


class LabelReader:
    """Use with a 'with' statement. Coordinates are window pixels, edges exclusive."""

    def __enter__(self):
        script = Path(__file__).resolve().parent.parent / "Read-iPhoneText.ps1"
        self._worker = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
             "Bypass", "-File", str(script), "-Server"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self._lines = Queue()
        self._reader = Thread(target=self._read_output, daemon=True)
        self._reader.start()
        return self

    def _read_output(self):
        try:
            for line in self._worker.stdout:
                self._lines.put(line)
        finally:
            self._lines.put(None)

    def __exit__(self, *_):
        try:
            self._worker.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self._worker.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self._worker.kill()
            self._worker.wait()
        self._reader.join()
        self._worker.stdout.close()

    def find(self, frame, target, region=None):
        """Return every matching box. Optional region uses (left, top, right, bottom)."""
        if not isinstance(target, str) or not target.strip():
            raise ValueError("A non-empty OCR label is required")
        left = top = 0
        if region is not None:
            frame = frame.crop(region)
            left, top = region[:2]
        # A top-down 32-bit BMP uses the existing BGRA rows without re-encoding.
        temp = tempfile.NamedTemporaryFile(prefix="iphone-ocr-", suffix=".bmp", delete=False)
        path = Path(temp.name)
        try:
            with temp:
                length = len(frame.bgra)
                temp.write(struct.pack("<2sIHHI", b"BM", 54 + length, 0, 0, 54))
                temp.write(struct.pack("<IiiHHIIiiII", 40, frame.width, -frame.height,
                                       1, 32, 0, length, 0, 0, 0, 0))
                temp.write(frame.bgra)
            request = json.dumps({"path": str(path), "target": target})
            try:
                self._worker.stdin.write(request + "\n")
                self._worker.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                raise RuntimeError("The Windows OCR worker has exited") from exc
            try:
                line = self._lines.get(timeout=15)
            except Empty as exc:
                self._worker.kill()
                self._worker.wait()
                raise RuntimeError("Windows OCR response timed out") from exc
            if line is None:
                raise RuntimeError("The Windows OCR worker exited without a result")
            try:
                result = json.loads(line)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Windows OCR failed: {line.strip()}") from exc
            if not result["ok"]:
                raise RuntimeError(result["error"])
            return [
                (left + m["x"], top + m["y"],
                 left + m["x"] + m["width"], top + m["y"] + m["height"])
                for m in result["matches"]
            ]
        finally:
            path.unlink(missing_ok=True)
