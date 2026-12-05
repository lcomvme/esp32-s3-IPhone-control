"""Local stdio MCP server for the mirrored iPhone and its BLE pointer."""

import argparse
import base64
from contextlib import ExitStack
import json
import math
import sys


VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TOKEN = {"type": "string", "minLength": 1, "description": "Token for the latest phone frame."}
POSITION = {
    "token": TOKEN,
    "space": {"type": "string", "enum": ["pixels", "normalized", "1000"],
              "description": "Coordinates in the returned phone image: integer pixel indices, "
                             "0..1, or 0..1000 inclusive. Origin is top left."},
    "x": {"type": "number", "minimum": 0, "description": "Horizontal position, increasing right."},
    "y": {"type": "number", "minimum": 0, "description": "Vertical position, increasing down."},
}


def tool(name, description, properties, required=()):
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": properties, "required": list(required),
        "additionalProperties": False,
    }}


TOOLS = {
    t["name"]: t for t in (
        tool("iphone_frame", "Capture the current AirPlay phone viewport. Returns an inline PNG, "
             "its pixel dimensions, and a fresh token for locating or acting on this screen.", {}),
        tool("iphone_find", "Find exact visible text with local Chinese OCR. Returns every matching "
             "box in viewport pixels and its normalized center. Pass the frame token to search that "
             "frame, or omit it to capture a fresh frame and token.", {
                 "label": {"type": "string", "minLength": 1, "description": "Text to locate."},
                 "token": TOKEN,
                 "region": {"type": "array", "items": {"type": "integer", "minimum": 0},
                            "minItems": 4, "maxItems": 4, "description":
                            "Optional [left,top,right,bottom] in viewport pixels. Right/bottom exclusive."},
             }, ("label",)),
        tool("iphone_move", "Move the iPhone pointer to a location on the referenced screen. "
             "Uses the ESP32. After acting, capture a new frame for further actions.",
             POSITION, POSITION),
        tool("iphone_click", "Move the iPhone pointer and click once at the target. Supply "
             "coordinates from the referenced phone image. After acting, capture a new frame.",
             POSITION, POSITION),
    )
}


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def arguments(name, args):
    if not isinstance(name, str) or name not in TOOLS:
        raise RpcError(-32602, "Unknown iPhone tool")
    schema = TOOLS[name]["inputSchema"]
    if not isinstance(args, dict) or set(args) - schema["properties"].keys():
        raise RpcError(-32602, "Unexpected tool arguments")
    if set(schema["required"]) - args.keys():
        raise RpcError(-32602, "Missing required tool argument")
    for key in ("token", "label"):
        if key in args and (not isinstance(args[key], str) or not args[key].strip()):
            raise RpcError(-32602, f"{key} must be a non-empty string")
    if "region" in args:
        box = args["region"]
        if (not isinstance(box, list) or len(box) != 4
                or any(type(v) is not int or v < 0 for v in box)
                or box[0] >= box[2] or box[1] >= box[3]):
            raise RpcError(-32602, "region must be a non-empty exclusive integer box")
    if "space" in args:
        space = args["space"]
        if space not in ("normalized", "1000", "pixels"):
            raise RpcError(-32602, "Unsupported coordinate space")
        for key in ("x", "y"):
            v = args[key]
            if (type(v) not in (int, float) or v < 0
                    or (type(v) is float and not math.isfinite(v))
                    or (space == "pixels" and type(v) is not int)
                    or (space == "normalized" and v > 1) or (space == "1000" and v > 1000)):
                raise RpcError(-32602, f"{key} is outside the coordinate space")
    return {"op": name.removeprefix("iphone_"), **args}


class Server:
    def __init__(self, stack, options):
        self.stack = stack
        self.options = options
        self.version = None
        self.service = None

    def call(self, params):
        request = arguments(params.get("name"), params.get("arguments", {}))
        try:
            if self.service is None:
                from phone_service import PhoneService
                self.service = self.stack.enter_context(PhoneService(**self.options))
            result = self.service.handle(request)
            content = [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]
            if request["op"] == "frame":
                ref = self.service.reference
                png = ref.frame.crop(ref.view).png_bytes()
                content.append({"type": "image", "mimeType": "image/png",
                                "data": base64.b64encode(png).decode("ascii")})
            return {"content": content, "isError": False}
        except Exception as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}

    def dispatch(self, method, params):
        if method == "ping":
            return {}
        if method == "initialize":
            requested = params.get("protocolVersion")
            if not isinstance(requested, str):
                raise RpcError(-32602, "Missing protocolVersion")
            if self.version:
                raise RpcError(-32600, "Session is already initialized")
            self.version = requested if requested in VERSIONS else VERSIONS[0]
            return {"protocolVersion": self.version, "capabilities": {"tools": {}},
                    "serverInfo": {"name": "iphone-s3-control", "version": "1.0.0"},
                    "instructions": "Use iphone_frame to see the phone. Reuse its token to find "
                                    "text or perform one pointer action on that screen."}
        if not self.version:
            raise RpcError(-32002, "Initialize the session first")
        if method == "tools/list":
            return {"tools": list(TOOLS.values())}
        if method == "tools/call":
            return self.call(params)
        raise RpcError(-32601, "Method not found")

    def receive(self, request):
        req_id = None
        try:
            if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
                    or not isinstance(request.get("method"), str)):
                raise RpcError(-32600, "Invalid JSON-RPC request")
            if "id" not in request:
                return None  # Never run tools from notifications.
            if type(request["id"]) not in (str, int):
                raise RpcError(-32600, "Invalid request id")
            req_id = request["id"]
            params = request.get("params", {})
            if not isinstance(params, dict):
                raise RpcError(-32602, "params must be an object")
            result = self.dispatch(request["method"], params)
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except RpcError as exc:
            return error(req_id, exc.code, str(exc))


def error(req_id, code, message):
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="COM6")
    parser.add_argument("--orientation", choices=("portrait", "landscape", "auto"), default="auto")
    options = vars(parser.parse_args())
    with ExitStack() as stack:
        server = Server(stack, options)
        for raw in sys.stdin.buffer:
            try:
                message = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                response = error(None, -32700, "Invalid JSON")
            else:
                if isinstance(message, list) and message and server.version == "2025-03-26":
                    response = [r for msg in message if (r := server.receive(msg)) is not None] or None
                else:
                    response = server.receive(message)
            if response is not None:
                line = json.dumps(response, ensure_ascii=False, separators=(",", ":"))
                sys.stdout.buffer.write(line.encode("utf-8") + b"\n")
                sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
