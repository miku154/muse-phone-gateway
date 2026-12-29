"""Phase 1 Driver: Streamable-HTTP MCP client speaking to android-remote-control-mcp (FOSS APK)."""

from __future__ import annotations

import json
import re
from typing import Any, Sequence

import httpx

from muse_phone.config import ArcMcpConfig
from muse_phone.drivers.base import PhoneDriver
from muse_phone.models import Bounds, GatewayActionResult, GesturePoint, ScreenState, UiNode

_SCREEN_RE = re.compile(
    r"screen:(?P<w>\d+)x(?P<h>\d+)"
    r"(?:\s+density:(?P<density>\d+))?"
    r"(?:\s+orientation:(?P<orient>\S+))?"
)
_KV_RE = re.compile(r"(?P<k>[a-zA-Z_]+):(?P<v>\S+)")


def parse_arc_screen_text(raw_text: str) -> ScreenState:
    """Parse ARC MCP compact screen dump into a structured ScreenState."""
    state = ScreenState(raw_text=raw_text)
    if not raw_text:
        return state

    lines = raw_text.splitlines()
    in_nodes_table = False
    candidate_windows: list[dict[str, str]] = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line == "---":
            continue

        if line.startswith("screen:"):
            m = _SCREEN_RE.search(line)
            if m:
                state.width = int(m.group("w"))
                state.height = int(m.group("h"))
                if m.group("density"):
                    state.density = int(m.group("density"))
                if m.group("orient"):
                    state.orientation = m.group("orient")
            continue

        if line.startswith("window:"):
            kv = {m.group("k"): m.group("v") for m in _KV_RE.finditer(line)}
            candidate_windows.append(kv)
            continue

        if line.startswith("node_id\t") or line.startswith("node_id "):
            in_nodes_table = True
            continue

        if line.startswith("hierarchy:") or line.startswith("cursor:"):
            in_nodes_table = False
            continue

        if in_nodes_table and "\t" in raw_line:
            cols = raw_line.split("\t")
            if len(cols) >= 7:
                node_id, cls_name, text, desc, res_id, bounds_raw, flags_raw = (
                    c.strip() for c in cols[:7]
                )
                flags = tuple(
                    f.strip()
                    for f in flags_raw.split(",")
                    if f.strip() and f.strip() != "-"
                )
                state.nodes.append(
                    UiNode(
                        node_id=node_id,
                        class_name="" if cls_name == "-" else cls_name,
                        text="" if text == "-" else text,
                        desc="" if desc == "-" else desc,
                        res_id="" if res_id == "-" else res_id,
                        bounds=Bounds.parse(bounds_raw),
                        flags=flags,
                    )
                )

    # Pick best foreground application window
    chosen_win = _select_foreground_window(candidate_windows)
    if chosen_win:
        state.foreground_package = chosen_win.get("pkg", "")
        state.window_title = chosen_win.get("title", "")
        state.activity = chosen_win.get("activity", "")

    return state


def _select_foreground_window(windows: list[dict[str, str]]) -> dict[str, str] | None:
    if not windows:
        return None
    # Priority 1: focused APPLICATION window
    for w in windows:
        if w.get("focused") == "true" and w.get("type") == "APPLICATION":
            return w
    # Priority 2: any APPLICATION window
    for w in windows:
        if w.get("type") == "APPLICATION":
            return w
    # Priority 3: any focused window
    for w in windows:
        if w.get("focused") == "true":
            return w
    return windows[0]


class ArcMcpDriver(PhoneDriver):
    """Connects to the phone's /mcp endpoint over Tailscale or encrypted HTTPS tunnel."""

    def __init__(
        self,
        config: ArcMcpConfig,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.cfg = config
        self._client = http_client or httpx.AsyncClient(timeout=config.timeout_seconds)
        self._owns_client = http_client is None
        self._session_id: str | None = None
        self._initialized = False
        self._rpc_id = 0
        self._tool_prefix: str | None = (
            f"android_{config.device_slug.strip()}_"
            if config.device_slug.strip()
            else None
        )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _next_id(self) -> int:
        self._rpc_id += 1
        return self._rpc_id

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.cfg.bearer_token:
            headers["Authorization"] = f"Bearer {self.cfg.bearer_token}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    async def _ensure_initialized(self) -> None:
        if self._initialized:
            return

        init_payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {
                    "name": "muse-phone-gateway",
                    "version": "0.1.0",
                },
            },
        }
        resp = await self._client.post(
            self.cfg.url,
            headers=self._headers(),
            json=init_payload,
        )
        resp.raise_for_status()
        if "mcp-session-id" in resp.headers:
            self._session_id = resp.headers["mcp-session-id"]

        # Best-effort initialized notification
        notif_payload = {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        }
        try:
            await self._client.post(
                self.cfg.url,
                headers=self._headers(),
                json=notif_payload,
            )
        except httpx.HTTPError:
            pass

        self._initialized = True

        # Auto-discover tool prefix in case device_slug is set on the phone
        if self._tool_prefix is None:
            await self._discover_tool_prefix()

    async def _discover_tool_prefix(self) -> None:
        try:
            result = await self._rpc_call("tools/list", {})
            tools = result.get("tools", []) if isinstance(result, dict) else []
            for tool in tools:
                name = tool.get("name", "")
                if name.endswith("get_screen_state"):
                    self._tool_prefix = name[: -len("get_screen_state")]
                    return
        except Exception:
            pass
        self._tool_prefix = "android_"

    def _tool_name(self, base_name: str) -> str:
        prefix = self._tool_prefix if self._tool_prefix is not None else "android_"
        return f"{prefix}{base_name}"

    async def _rpc_call(
        self,
        method: str,
        params: dict[str, Any],
        _retry_on_session_loss: bool = True,
    ) -> dict[str, Any]:
        if method != "initialize":
            await self._ensure_initialized()

        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": method,
            "params": params,
        }
        resp = await self._client.post(
            self.cfg.url,
            headers=self._headers(),
            json=payload,
        )

        # Handle expired stateful MCP session transparently
        if resp.status_code in (404, 410) and self._session_id and _retry_on_session_loss:
            self._session_id = None
            self._initialized = False
            await self._ensure_initialized()
            return await self._rpc_call(method, params, _retry_on_session_loss=False)

        resp.raise_for_status()
        if "mcp-session-id" in resp.headers:
            self._session_id = resp.headers["mcp-session-id"]

        body = self._decode_mcp_response(resp)
        if "error" in body and body["error"]:
            err = body["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise RuntimeError(f"Phone MCP RPC error ({method}): {msg}")

        res = body.get("result")
        return res if isinstance(res, dict) else {"value": res}

    @staticmethod
    def _decode_mcp_response(resp: httpx.Response) -> dict[str, Any]:
        content_type = resp.headers.get("content-type", "").lower()
        text = resp.text.strip()
        if "text/event-stream" in content_type or text.startswith("event:") or text.startswith("data:"):
            last_json: dict[str, Any] = {}
            for line in text.splitlines():
                stripped = line.strip()
                if stripped.startswith("data:"):
                    data_str = stripped[len("data:") :].strip()
                    if data_str:
                        parsed = json.loads(data_str)
                        if isinstance(parsed, dict):
                            last_json = parsed
            if last_json:
                return last_json
        parsed_body = resp.json()
        return parsed_body if isinstance(parsed_body, dict) else {"result": parsed_body}

    async def call_phone_tool(self, base_tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        full_name = self._tool_name(base_tool_name)
        result = await self._rpc_call(
            "tools/call",
            {"name": full_name, "arguments": arguments},
        )
        if result.get("isError"):
            err_texts = [
                item.get("text", "")
                for item in result.get("content", [])
                if isinstance(item, dict) and item.get("type") == "text"
            ]
            raise RuntimeError(
                f"手机端执行 `{full_name}` 返回错误: {' '.join(err_texts).strip() or result}"
            )
        return result

    async def get_screen_state(
        self,
        include_screenshot: bool = True,
        annotate: bool = True,
    ) -> ScreenState:
        result = await self.call_phone_tool(
            "get_screen_state",
            {
                "include_screenshot": bool(include_screenshot),
                "annotate": bool(annotate),
                "include_offscreen": False,
                "include_hierarchy": False,
            },
        )
        content_items = result.get("content", [])
        text_chunks: list[str] = []
        img_b64: str | None = None
        img_mime = "image/jpeg"

        for item in content_items:
            if not isinstance(item, dict):
                continue
            ctype = item.get("type")
            if ctype == "text" and item.get("text"):
                text_chunks.append(str(item["text"]))
            elif ctype == "image" and item.get("data"):
                img_b64 = str(item["data"])
                img_mime = str(item.get("mimeType") or "image/jpeg")

        raw_text = "\n".join(text_chunks)
        state = parse_arc_screen_text(raw_text)
        state.screenshot_base64 = img_b64
        state.screenshot_mime_type = img_mime
        return state

    async def execute_gesture(
        self,
        path: Sequence[GesturePoint],
    ) -> GatewayActionResult:
        serialized_path = [pt.to_dict() for pt in path]
        result = await self.call_phone_tool(
            "custom_gesture",
            {"paths": [serialized_path]},
        )
        msg = self._extract_text(result) or "手势执行完成"
        return GatewayActionResult(
            ok=True,
            message=msg,
            details={
                "points_count": len(serialized_path),
                "duration_ms": serialized_path[-1]["time"] if serialized_path else 0,
                "start": serialized_path[0] if serialized_path else None,
                "end": serialized_path[-1] if serialized_path else None,
            },
        )

    async def input_text(
        self,
        text: str,
        node_id: str,
        clear_first: bool = False,
    ) -> GatewayActionResult:
        tool_base = "type_replace_text" if clear_first else "type_append_text"
        result = await self.call_phone_tool(
            tool_base,
            {
                "node_id": node_id,
                "text": text,
                "typing_speed": self.cfg.default_typing_speed_ms,
            },
        )
        msg = self._extract_text(result) or f"已在节点 {node_id} 输入文本"
        return GatewayActionResult(
            ok=True,
            message=msg,
            details={"node_id": node_id, "clear_first": clear_first, "length": len(text)},
        )

    async def system_action(
        self,
        action: str,
        package_id: str | None = None,
    ) -> GatewayActionResult:
        act = action.strip().upper()
        mapping = {
            "HOME": ("press_home", {}),
            "BACK": ("press_back", {}),
            "RECENTS": ("press_recents", {}),
            "DISMISS_KEYBOARD": ("dismiss_keyboard", {}),
            "NOTIFICATIONS": ("open_notifications", {}),
        }
        if act == "OPEN_APP":
            if not package_id:
                raise ValueError("action='OPEN_APP' 时必须提供 app_name 或包名")
            tool_base, args = "open_app", {"package_id": package_id}
        elif act in mapping:
            tool_base, args = mapping[act]
        else:
            raise ValueError(
                f"不支持的系统动作 '{action}'。可选值: HOME, BACK, RECENTS, DISMISS_KEYBOARD, NOTIFICATIONS, OPEN_APP"
            )

        result = await self.call_phone_tool(tool_base, args)
        msg = self._extract_text(result) or f"已执行系统动作 {act}"
        return GatewayActionResult(
            ok=True,
            message=msg,
            details={"action": act, "package_id": package_id},
        )

    @staticmethod
    def _extract_text(result: dict[str, Any]) -> str:
        items = result.get("content", [])
        chunks = [
            str(i.get("text", "")).strip()
            for i in items
            if isinstance(i, dict) and i.get("type") == "text"
        ]
        return " ".join(c for c in chunks if c)
