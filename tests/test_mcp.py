"""Exercise MCP without loading Windows APIs or controlling a connected device."""

import base64
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


CONTROL = Path(__file__).resolve().parents[1] / "PhoneControl"
sys.path.insert(0, str(CONTROL))
from muse_mcp import Server, VERSIONS


def rpc(method, params=None, ident=1):
    return {"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {}}


def initialize(server, version=VERSIONS[0]):
    return server.receive(rpc("initialize", {"protocolVersion": version,
                                           "capabilities": {}, "clientInfo": {
                                               "name": "offline-test", "version": "1"}}))


class McpTests(unittest.TestCase):
    def test_stdio_handshake_notifications_and_errors(self):
        requests = [
            json.dumps(rpc("initialize", {"protocolVersion": "2025-06-18"})),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps(rpc("tools/list", ident=2)),
            "{",
            json.dumps(rpc("tools/call", {"name": "iphone_frame",
                                         "arguments": {"path": "arbitrary.png"}}, ident=3)),
            json.dumps(rpc("ping", ident=4)),
        ]
        result = subprocess.run(
            [sys.executable, "-B", "-S", str(CONTROL / "muse_mcp.py")],
            input="\n".join(requests)+"\n", capture_output=True, encoding="utf-8", timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(responses), 5)
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual({t["name"] for t in responses[1]["result"]["tools"]},
                         {"iphone_frame", "iphone_find", "iphone_move", "iphone_click"})
        self.assertEqual(responses[2]["error"]["code"], -32700)
        self.assertEqual(responses[3]["error"]["code"], -32602)
        self.assertEqual(responses[4]["result"], {})

    def test_negotiation_and_discovery_never_import_device_service(self):
        for version in (*VERSIONS, "unknown-version"):
            with self.subTest(version=version), ExitStack() as stack:
                with patch.dict(sys.modules, {"phone_service": None}):
                    server = Server(stack, {})
                    reply = initialize(server, version)
                    self.assertEqual(reply["result"]["protocolVersion"],
                                     version if version in VERSIONS else VERSIONS[0])
                    self.assertIn("tools", server.receive(rpc("tools/list"))["result"])
                    self.assertIsNone(server.service)
                    notification = {"jsonrpc": "2.0", "method": "tools/call",
                                    "params": {"name": "iphone_click", "arguments": {}}}
                    self.assertIsNone(server.receive(notification))

    def test_service_is_lazy_reused_and_closed(self):
        service = Mock()
        frame = Mock()
        frame.crop.return_value.png_bytes.return_value = b"test-png-bytes"
        service.reference = SimpleNamespace(frame=frame, view=(8, 31, 508, 1112))
        service.handle.return_value = {"token": "frame-1", "size": [500, 1081]}
        context = Mock()
        context.__enter__ = Mock(return_value=service)
        context.__exit__ = Mock(return_value=False)
        module = ModuleType("phone_service")
        module.PhoneService = Mock(return_value=context)
        with patch.dict(sys.modules, {"phone_service": module}), ExitStack() as stack:
            server = Server(stack, {"port": "COM42", "orientation": "portrait"})
            initialize(server)
            module.PhoneService.assert_not_called()
            response = server.receive(rpc("tools/call", {"name": "iphone_frame"}))["result"]
            self.assertFalse(response["isError"])
            self.assertEqual(json.loads(response["content"][0]["text"])["token"], "frame-1")
            self.assertEqual(base64.b64decode(response["content"][1]["data"]), b"test-png-bytes")
            service.handle.side_effect = RuntimeError("test device disconnected")
            response = server.receive(rpc("tools/call", {"name": "iphone_frame"}))["result"]
            self.assertTrue(response["isError"])
            self.assertEqual(response["content"][0]["text"], "test device disconnected")
            module.PhoneService.assert_called_once_with(port="COM42", orientation="portrait")
        context.__exit__.assert_called_once()

    def test_bad_action_arguments_do_not_start_service(self):
        invalid = [
            {"token": "a", "space": "normalized", "x": float("nan"), "y": 0},
            {"token": "a", "space": "normalized", "x": 2, "y": 0},
            {"token": "a", "space": "pixels", "x": 1.5, "y": 0},
            {"token": "a", "space": "pixels", "x": True, "y": 0},
            {"token": "a", "space": "pixels", "x": 1},
        ]
        with ExitStack() as stack, patch.dict(sys.modules, {"phone_service": None}):
            server = Server(stack, {})
            initialize(server)
            for args in invalid:
                with self.subTest(args=args):
                    response = server.receive(rpc("tools/call", {"name": "iphone_click",
                                                                "arguments": args}))
                    self.assertEqual(response["error"]["code"], -32602)
                    self.assertIsNone(server.service)


if __name__ == "__main__":
    unittest.main()
