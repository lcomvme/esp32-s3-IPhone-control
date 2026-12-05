"""USB serial transport for the native ESP32-S3 BLE HID bridge on Windows."""

import ctypes
from ctypes import wintypes
import re
import time


class _DCB(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD), ("baud", wintypes.DWORD),
        ("flags", wintypes.DWORD), ("reserved", wintypes.WORD),
        ("xon_limit", wintypes.WORD), ("xoff_limit", wintypes.WORD),
        ("byte_size", wintypes.BYTE), ("parity", wintypes.BYTE),
        ("stop_bits", wintypes.BYTE), ("xon_char", ctypes.c_char),
        ("xoff_char", ctypes.c_char), ("error_char", ctypes.c_char),
        ("eof_char", ctypes.c_char), ("event_char", ctypes.c_char),
        ("reserved1", wintypes.WORD),
    ]


class _Timeouts(ctypes.Structure):
    _fields_ = [
        ("read_interval", wintypes.DWORD), ("read_multiplier", wintypes.DWORD),
        ("read_constant", wintypes.DWORD), ("write_multiplier", wintypes.DWORD),
        ("write_constant", wintypes.DWORD),
    ]


_kernel = ctypes.WinDLL("kernel32", use_last_error=True)


def _api(name, result, *arguments):
    function = getattr(_kernel, name)
    function.argtypes = arguments
    function.restype = result
    return function


_open = _api("CreateFileW", wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD,
             wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
_close = _api("CloseHandle", wintypes.BOOL, wintypes.HANDLE)
_get_state = _api("GetCommState", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(_DCB))
_set_state = _api("SetCommState", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(_DCB))
_set_timeouts = _api("SetCommTimeouts", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(_Timeouts))
_purge = _api("PurgeComm", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD)
_io_args = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID)
_read = _api("ReadFile", wintypes.BOOL, *_io_args)
_write = _api("WriteFile", wintypes.BOOL, *_io_args)


def _check(ok):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())


class Bridge:
    def __init__(self, port="COM6"):
        if not re.fullmatch(r"COM[1-9][0-9]*", port, re.I):
            raise ValueError("Expected a Windows serial port such as COM6")
        self.port = port
        self.handle = None
        self.pending = bytearray()

    def __enter__(self):
        if self.handle is not None:
            raise RuntimeError("Serial port is already open")
        handle = _open("\\\\.\\" + self.port, 0xC0000000, 0, None, 3, 0, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        self.handle = handle
        self.pending.clear()
        try:
            state = _DCB()
            state.length = ctypes.sizeof(state)
            _check(_get_state(handle, ctypes.byref(state)))
            state.baud, state.byte_size, state.parity, state.stop_bits = 115200, 8, 0, 0
            state.flags = 1  # Binary. DTR, RTS and flow control disabled.
            _check(_set_state(handle, ctypes.byref(state)))
            # Return when a byte is available, or after 40 ms.
            timeouts = _Timeouts(0xFFFFFFFF, 0xFFFFFFFF, 40, 0, 1000)
            _check(_set_timeouts(handle, ctypes.byref(timeouts)))
            _check(_purge(handle, 8))  # PURGE_RXCLEAR, before sending any commands.
            self.barrier()
            return self
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.handle is not None:
            handle, self.handle = self.handle, None
            _check(_close(handle))

    def __exit__(self, *exc):
        self.close()

    def _send(self, line):
        if self.handle is None:
            raise RuntimeError("Serial port is closed")
        data = (line + "\n").encode("ascii")
        buffer = ctypes.create_string_buffer(data)
        count = wintypes.DWORD()
        _check(_write(self.handle, buffer, len(data), ctypes.byref(count), None))
        if count.value != len(data):
            self.close()
            raise OSError("Incomplete write to the ESP32")

    def move(self, dx, dy):
        if not isinstance(dx, int) or not isinstance(dy, int):
            raise ValueError("Mouse deltas must be integers")
        self._send(f"M {dx},{dy}")

    def click(self):
        self._send("C")

    def type_text(self, value):
        if not re.fullmatch(r"[A-Za-z0-9 .,\-]*", value):
            raise ValueError("Unsupported character for this HID firmware")
        for start in range(0, len(value), 40):
            self._send("T " + value[start:start + 40])
            self.barrier(timeout=5)

    def key(self, value):
        if value not in ("enter", "tab", "esc", "backspace"):
            raise ValueError("Unsupported HID key")
        self._send("K " + value)

    def barrier(self, timeout=2):
        """Finish preceding serial commands and check the BLE connection state."""
        self._send("S")
        end = time.monotonic() + timeout
        buffer = ctypes.create_string_buffer(256)
        count = wintypes.DWORD()
        errors = []
        try:
            while time.monotonic() < end:
                while b"\n" in self.pending:
                    raw, _, remainder = self.pending.partition(b"\n")
                    self.pending = bytearray(remainder)
                    line = raw.rstrip(b"\r").decode("ascii", "replace")
                    if line == "0":
                        raise ConnectionError("Phone BLE connection is offline or unencrypted")
                    if line == "1":
                        if errors:
                            raise OSError("ESP32: " + ", ".join(errors))
                        return True
                    if "ERROR" in line or line == "BLE_DISCONNECTED":
                        errors.append(line)
                _check(_read(self.handle, buffer, len(buffer), ctypes.byref(count), None))
                self.pending.extend(buffer.raw[:count.value])
            detail = ", ".join(errors) or "no complete status reply"
            raise TimeoutError(f"ESP32 status timed out: {detail}")
        except BaseException:
            # After a timeout an old S reply could be misread by a later command.
            self.close()
            raise
