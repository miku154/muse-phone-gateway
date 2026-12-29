"""Standards-compliant MCP Server (stdio & Streamable HTTP) exposing the 8 MusePhone tools.

Implemented natively on JSON-RPC 2.0 (supporting MCP protocol versions 2024-11-05 & 2025-03-26)
so deployment on any Linux VM requires only `httpx` and `pyyaml` with zero SDK version fragility.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from muse_phone import __version__
from muse_phone.config import GatewayConfig
from muse_phone.gateway import PhoneGatewayService

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

SERVER_INSTRUCTIONS = (
    "你正在通过 MusePhone 安全拟人网关操控用户的 vivo (OriginOS) 安卓手机。\n"
    "操作铁律：\n"
    "1. 严格遵循『phone_observe 看屏 -> 执行单步操作 -> phone_observe 验证结果』闭环，严禁盲猜连点多步。\n"
    "2. 点击、长按、输入优先传入 phone_observe 返回的 `node_id`；拖放桌面图标到空白网格或操作无节点画布时，使用 `0~1000` 归一化相对坐标。\n"
    "3. 美化/移动桌面图标请使用 `phone_drag`（底层已自动合成“原地按住 650ms 激活编辑拖拽 -> 弧线平滑移动 -> 目标格停稳 180ms 松手”手势，切勿用 phone_swipe 拖图标）。\n"
    "4. 遇到密码、支付、锁屏或网关提示安全熔断时，立即调用 `phone_human_gate(mode='request_help')` 请用户本人处理。"
)

TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "phone_observe",
        "description": "观察当前手机屏幕：返回前台应用、可见 UI 控件列表（含 node_id 与 0~1000 归一化中心坐标）及带标注框的屏幕截图。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_screenshot": {
                    "type": "boolean",
                    "default": True,
                    "description": "是否附带屏幕标注截图（默认 true）",
                },
                "interactive_only": {
                    "type": "boolean",
                    "default": False,
                    "description": "是否仅列出可点击/可长按/可编辑控件以节省上下文（默认 false）",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "phone_tap",
        "description": "拟人手指点击：优先传入 `node_id`（自动在控件安全区内高斯随机落点），或传入 `0~1000` 归一化坐标 (x, y)。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {
                    "type": "string",
                    "description": "phone_observe 返回的目标控件 node_id（优先推荐）",
                },
                "x": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1000,
                    "description": "0~1000 归一化横向坐标（未提供 node_id 时使用）",
                },
                "y": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1000,
                    "description": "0~1000 归一化纵向坐标（未提供 node_id 时使用）",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "phone_long_press",
        "description": "拟人手指长按（默认 720ms，带生理微颤）：用于长按桌面空白处/图标呼出编辑菜单或长按消息菜单。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string", "description": "目标控件 node_id"},
                "x": {"type": "number", "minimum": 0, "maximum": 1000},
                "y": {"type": "number", "minimum": 0, "maximum": 1000},
                "duration_ms": {
                    "type": "integer",
                    "default": 720,
                    "minimum": 450,
                    "maximum": 3000,
                    "description": "长按持续毫秒数（默认 720）",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "phone_drag",
        "description": (
            "桌面美化与拖拽专用工具：将图标/小组件从起点拖到终点。"
            "自动执行『原地按住 hold_ms(默认650ms) 提起图标 -> 贝塞尔平滑移动 -> 目标格停稳松手』。"
            "起点与终点均可传 node_id（如把图标拖进另一图标建文件夹）或 0~1000 归一化坐标（如拖到桌面空白网格）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "from_node_id": {"type": "string", "description": "要拖动的起点控件 node_id"},
                "from_x": {"type": "number", "minimum": 0, "maximum": 1000},
                "from_y": {"type": "number", "minimum": 0, "maximum": 1000},
                "to_node_id": {"type": "string", "description": "目标位置控件 node_id（如合并文件夹）"},
                "to_x": {"type": "number", "minimum": 0, "maximum": 1000, "description": "目标位置 0~1000 归一化 X"},
                "to_y": {"type": "number", "minimum": 0, "maximum": 1000, "description": "目标位置 0~1000 归一化 Y"},
                "hold_ms": {
                    "type": "integer",
                    "default": 650,
                    "minimum": 450,
                    "maximum": 2000,
                    "description": "起拖动前的原地长按激活毫秒数（vivo OriginOS 桌面推荐 650）",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "phone_swipe",
        "description": (
            "拟人贝塞尔弧线滑动翻页：可传 `direction` ('up'向上滑看下页 / 'down'向下滑 / 'left'左滑去右一屏 / 'right'右滑去左一屏)，"
            "或传 0~1000 归一化起止坐标 start_x, start_y, end_x, end_y。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "direction": {
                    "type": "string",
                    "enum": ["up", "down", "left", "right"],
                    "description": "手指滑动方向",
                },
                "start_x": {"type": "number", "minimum": 0, "maximum": 1000},
                "start_y": {"type": "number", "minimum": 0, "maximum": 1000},
                "end_x": {"type": "number", "minimum": 0, "maximum": 1000},
                "end_y": {"type": "number", "minimum": 0, "maximum": 1000},
                "speed": {
                    "type": "string",
                    "enum": ["fast", "normal", "slow"],
                    "default": "normal",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "phone_type",
        "description": "向输入框直接填入中英文文本（免切换手机输入法）。可指定输入框 `node_id`，不传则自动寻找当前聚焦输入框；`clear_first=True` 时先清空原内容。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要输入的中英文内容"},
                "node_id": {"type": "string", "description": "目标输入框 node_id（可选）"},
                "clear_first": {
                    "type": "boolean",
                    "default": False,
                    "description": "输入前是否替换清空原有文字",
                },
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "phone_system",
        "description": (
            "系统级导航与应用启动：action 可选 'HOME'(回桌面)、'BACK'(返回)、'RECENTS'(多任务)、"
            "'DISMISS_KEYBOARD'(收起键盘)、'NOTIFICATIONS'(通知栏)、'OPEN_APP'(需同时传 app_name，支持如 '设置'、'微信' 或包名)。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "HOME",
                        "BACK",
                        "RECENTS",
                        "DISMISS_KEYBOARD",
                        "NOTIFICATIONS",
                        "OPEN_APP",
                    ],
                },
                "app_name": {
                    "type": "string",
                    "description": "当 action='OPEN_APP' 时传入应用中文名（如 '设置'、'微信'）或 Android 包名",
                },
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "phone_human_gate",
        "description": (
            "人工协同与安全确认闸门：\n"
            "- mode='request_help'：遇到锁屏、支付密码、验证码或不确定风险时主动挂起求助机主（传入 reason）；\n"
            "- mode='confirm_action'：当点击『发送/删除/卸载』等二级敏感按钮被网关拦截后，先在对话中询问用户并获同意，再传入网关给出的 target_fingerprint 与用户的确认原话摘要 user_reply_summary 解锁单步执行。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["request_help", "confirm_action"],
                    "default": "request_help",
                },
                "reason": {"type": "string", "description": "请求机主协助的原因说明"},
                "target_fingerprint": {
                    "type": "string",
                    "description": "网关拦截提示中返回的 GATE-XXXX 指纹码",
                },
                "user_reply_summary": {
                    "type": "string",
                    "description": "用户在聊天中明确同意执行的回复摘要",
                },
            },
            "additionalProperties": False,
        },
    },
]


class MusePhoneMcpDispatcher:
    """JSON-RPC 2.0 MCP request router backed by PhoneGatewayService."""

    def __init__(self, service: PhoneGatewayService) -> None:
        self.service = service

    async def handle_jsonrpc(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """Process a single JSON-RPC 2.0 message; returns None for notifications."""
        method = msg.get("method", "")
        has_id = "id" in msg and msg["id"] is not None
        req_id = msg.get("id")
        params = msg.get("params") or {}

        # Notifications must not produce a JSON-RPC response object
        if not has_id:
            return None

        try:
            if method == "initialize":
                client_ver = str(params.get("protocolVersion", ""))
                negotiated = (
                    client_ver
                    if client_ver in SUPPORTED_PROTOCOL_VERSIONS
                    else SUPPORTED_PROTOCOL_VERSIONS[0]
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": negotiated,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {
                            "name": "muse-phone-gateway",
                            "version": __version__,
                        },
                        "instructions": SERVER_INSTRUCTIONS,
                    },
                }

            if method == "ping":
                return {"jsonrpc": "2.0", "id": req_id, "result": {}}

            if method == "tools/list":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"tools": TOOLS_SCHEMA},
                }

            if method == "tools/call":
                tool_name = str(params.get("name", ""))
                args = params.get("arguments") or {}
                result_payload = await self._dispatch_tool(tool_name, args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": result_payload,
                }

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32603, "message": str(exc)},
            }

    async def _dispatch_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            if name == "phone_observe":
                obs = await self.service.observe(
                    include_screenshot=bool(args.get("include_screenshot", True)),
                    interactive_only=bool(args.get("interactive_only", False)),
                )
                content: list[dict[str, Any]] = [
                    {"type": "text", "text": obs.summary_text}
                ]
                if obs.screenshot_base64 and not obs.blocked:
                    content.append(
                        {
                            "type": "image",
                            "data": obs.screenshot_base64,
                            "mimeType": obs.screenshot_mime_type,
                        }
                    )
                return {"content": content, "isError": False}

            if name == "phone_tap":
                text = await self.service.tap(
                    node_id=args.get("node_id"),
                    x=args.get("x"),
                    y=args.get("y"),
                )
            elif name == "phone_long_press":
                text = await self.service.long_press(
                    node_id=args.get("node_id"),
                    x=args.get("x"),
                    y=args.get("y"),
                    duration_ms=int(args.get("duration_ms", 720)),
                )
            elif name == "phone_drag":
                text = await self.service.drag(
                    from_node_id=args.get("from_node_id"),
                    from_x=args.get("from_x"),
                    from_y=args.get("from_y"),
                    to_node_id=args.get("to_node_id"),
                    to_x=args.get("to_x"),
                    to_y=args.get("to_y"),
                    hold_ms=int(args.get("hold_ms", 650)),
                )
            elif name == "phone_swipe":
                text = await self.service.swipe(
                    direction=args.get("direction"),
                    start_x=args.get("start_x"),
                    start_y=args.get("start_y"),
                    end_x=args.get("end_x"),
                    end_y=args.get("end_y"),
                    speed=str(args.get("speed", "normal")),
                )
            elif name == "phone_type":
                text = await self.service.type_text(
                    text=str(args["text"]),
                    node_id=args.get("node_id"),
                    clear_first=bool(args.get("clear_first", False)),
                )
            elif name == "phone_system":
                text = await self.service.system_action(
                    action=str(args["action"]),
                    app_name=args.get("app_name"),
                )
            elif name == "phone_human_gate":
                text = await self.service.human_gate(
                    mode=str(args.get("mode", "request_help")),
                    reason=str(args.get("reason", "")),
                    target_fingerprint=str(args.get("target_fingerprint", "")),
                    user_reply_summary=str(args.get("user_reply_summary", "")),
                )
            else:
                return {
                    "content": [{"type": "text", "text": f"未知工具 `{name}`"}],
                    "isError": True,
                }

            return {"content": [{"type": "text", "text": text}], "isError": False}
        except Exception as exc:
            return {
                "content": [{"type": "text", "text": f"操作执行异常: {exc}"}],
                "isError": True,
            }


async def run_stdio_server(dispatcher: MusePhoneMcpDispatcher) -> None:
    """Run MCP server over newline-delimited UTF-8 JSON-RPC stdio."""
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    loop = asyncio.get_running_loop()
    try:
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue
            try:
                msg = json.loads(stripped)
            except json.JSONDecodeError as exc:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                sys.stdout.write(json.dumps(err_resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue

            resp = await dispatcher.handle_jsonrpc(msg)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    finally:
        await dispatcher.service.close()


def run_streamable_http_server(
    dispatcher: MusePhoneMcpDispatcher,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> None:
    """Run MCP Streamable HTTP server on /mcp (plus /health)."""
    loop = asyncio.new_event_loop()
    thread_lock = threading.Lock()

    class McpHttpHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(f"[muse-phone-gateway] {fmt % args}\n")

        def do_GET(self) -> None:  # noqa: N802
            if self.path.rstrip("/") == "/health":
                body = json.dumps({"status": "ok", "version": __version__}).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            if self.path.rstrip("/") != "/mcp":
                self.send_response(HTTPStatus.NOT_FOUND)
                self.end_headers()
                return

            length = int(self.headers.get("Content-Length", "0"))
            raw_bytes = self.rfile.read(length)
            try:
                msg = json.loads(raw_bytes.decode("utf-8"))
            except Exception as exc:
                err = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"Invalid JSON: {exc}"},
                    }
                ).encode("utf-8")
                self.send_response(HTTPStatus.BAD_REQUEST)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return

            # Serialize execution safely onto our dedicated asyncio event loop across HTTP threads
            with thread_lock:
                resp = loop.run_until_complete(dispatcher.handle_jsonrpc(msg))
            if resp is None:
                self.send_response(HTTPStatus.ACCEPTED)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            payload = json.dumps(resp, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    httpd = ThreadingHTTPServer((host, port), McpHttpHandler)

    sys.stderr.write(f"MusePhone MCP Gateway listening on http://{host}:{port}/mcp\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        loop.run_until_complete(dispatcher.service.close())
        loop.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="MusePhone Humanized & Secure MCP Gateway")
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to config.yaml (or set MUSE_PHONE_CONFIG)",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="MCP transport mode for Muse to connect (default: stdio)",
    )
    parser.add_argument(
        "--host",
        type=str,
        default="127.0.0.1",
        help="Bind host when using streamable-http transport",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Bind port when using streamable-http transport",
    )
    args = parser.parse_args()

    cfg = GatewayConfig.load(args.config)
    service = PhoneGatewayService(cfg)
    dispatcher = MusePhoneMcpDispatcher(service)

    if args.transport == "stdio":
        asyncio.run(run_stdio_server(dispatcher))
    else:
        run_streamable_http_server(dispatcher, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
