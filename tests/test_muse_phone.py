"""Comprehensive unit & mock-transport integration tests for MusePhone Gateway."""

from __future__ import annotations

import json
import math
import random
import tempfile
import unittest
from pathlib import Path

import httpx

from muse_phone.config import ArcMcpConfig, GatewayConfig, GuardrailsConfig, HumanizerConfig
from muse_phone.drivers.arc_mcp import ArcMcpDriver, parse_arc_screen_text
from muse_phone.gateway import PhoneGatewayService
from muse_phone.guardrails import SecurityGuardrails
from muse_phone.humanizer import Humanizer
from muse_phone.models import Bounds, ScreenState
from muse_phone.server import MusePhoneMcpDispatcher


SAMPLE_HOME_DUMP = """\
screen:1260x2800 density:480 orientation:portrait
---
window:1 type:SYSTEM pkg:com.android.systemui title:StatusBar layer:1 focused:false
window:2 type:APPLICATION pkg:com.bbk.launcher2 title:OriginOS桌面 activity:.Launcher layer:0 focused:true
---
node_id\tclass\ttext\tdesc\tres_id\tbounds\tflags
node_101\tTextView\t设置\t设置图标\tcom.bbk.launcher2:id/icon\t120,400,300,580\ton,clk,lclk,ena
node_102\tTextView\t相册\t相册图标\tcom.bbk.launcher2:id/icon\t380,400,560,580\ton,clk,lclk,ena
node_103\tEditText\t-\t搜索应用\tcom.bbk.launcher2:id/search\t100,180,1160,290\ton,clk,edt,foc,ena
node_104\tButton\t删除\t删除按钮\tcom.bbk.launcher2:id/del\t800,2200,1050,2340\ton,clk,ena
hierarchy:
node_101
node_102
"""

SAMPLE_ALIPAY_DUMP = """\
screen:1260x2800 density:480 orientation:portrait
---
window:9 type:APPLICATION pkg:com.eg.android.AlipayGphone title:支付宝 activity:.Main layer:0 focused:true
---
node_id\tclass\ttext\tdesc\tres_id\tbounds\tflags
node_901\tTextView\t余额 88888.00\t-\t-\t100,300,600,400\ton,ena
"""

SAMPLE_PAYMENT_DIALOG_DUMP = """\
screen:1260x2800 density:480 orientation:portrait
---
window:5 type:APPLICATION pkg:com.sankuai.meituan title:收银台 activity:.PayActivity layer:0 focused:true
---
node_id\tclass\ttext\tdesc\tres_id\tbounds\tflags
node_501\tButton\t确认支付\t-\tcom.sankuai.meituan:id/pay_btn\t200,2300,1060,2480\ton,clk,ena
"""


class HumanizerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.humanizer = Humanizer(HumanizerConfig(), rng=random.Random(42))

    def test_bounds_sampling_stays_within_safe_interior_and_varies(self) -> None:
        b = Bounds(left=100, top=400, right=300, bottom=600)
        pts = {self.humanizer.pick_point_in_bounds(b, 1260, 2800) for _ in range(20)}
        # Should not robotically hit the exact same pixel 20 times
        self.assertGreater(len(pts), 8)
        for px, py in pts:
            self.assertTrue(140 <= px <= 260, f"px={px} outside safe interior")
            self.assertTrue(440 <= py <= 560, f"py={py} outside safe interior")

    def test_drag_icon_path_has_three_phases_and_strict_monotonic_times(self) -> None:
        path = self.humanizer.build_drag_icon_path(
            start_x=210,
            start_y=490,
            end_x=880,
            end_y=1420,
            screen_w=1260,
            screen_h=2800,
            hold_ms=650,
            settle_ms=180,
        )
        self.assertGreaterEqual(len(path), 15)
        self.assertEqual(path[0].time, 0)

        # Verify strictly increasing timestamps & screen bounds
        for prev, curr in zip(path, path[1:]):
            self.assertGreater(curr.time, prev.time)
            self.assertTrue(0 <= curr.x < 1260)
            self.assertTrue(0 <= curr.y < 2800)

        # Phase 1: first 3 points hold stationary within <=1.5px so OriginOS picks up icon
        for hold_pt in path[:3]:
            self.assertLessEqual(math.hypot(hold_pt.x - 210, hold_pt.y - 490), 2.0)
        self.assertGreaterEqual(path[2].time, 600)

        # Phase 3: last 2 points settle steadily on target grid cell
        self.assertEqual(path[-1].x, 880)
        self.assertEqual(path[-1].y, 1420)
        self.assertEqual(path[-2].x, 880)
        self.assertEqual(path[-2].y, 1420)
        self.assertGreaterEqual(path[-1].time - path[-3].time, 140)

    def test_bezier_swipe_is_curved_not_collinear(self) -> None:
        path = self.humanizer.build_swipe_path(600, 2100, 600, 700, 1260, 2800)
        # Straight vertical swipe has x=600 at endpoints, but Bezier arc deviates mid-flight
        max_x_deviation = max(abs(pt.x - 600) for pt in path[1:-1])
        self.assertGreater(max_x_deviation, 10)


class GatewayAndGuardrailsTests(unittest.IsolatedAsyncioTestCase):
    def _build_mock_transport(self, screen_State_holder: dict[str, str], recorded_calls: list[dict]) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode("utf-8"))
            method = payload.get("method")
            rpc_id = payload.get("id", 1)

            if method == "initialize":
                return httpx.Response(
                    200,
                    headers={"Mcp-Session-Id": "sess-vivo-001", "Content-Type": "application/json"},
                    json={"jsonrpc": "2.0", "id": rpc_id, "result": {"protocolVersion": "2025-03-26"}},
                )

            if method == "notifications/initialized":
                return httpx.Response(202, text="")

            if method == "tools/list":
                # Simulate phone configured with device_slug='vivo' -> android_vivo_<tool>
                return httpx.Response(
                    200,
                    headers={"Content-Type": "application/json"},
                    json={
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "result": {
                            "tools": [
                                {"name": "android_vivo_get_screen_state"},
                                {"name": "android_vivo_custom_gesture"},
                                {"name": "android_vivo_type_append_text"},
                                {"name": "android_vivo_press_home"},
                                {"name": "android_vivo_open_app"},
                            ]
                        },
                    },
                )

            if method == "tools/call":
                params = payload["params"]
                recorded_calls.append(params)
                tname = params["name"]
                if tname.endswith("get_screen_state"):
                    content = [{"type": "text", "text": screen_State_holder["dump"]}]
                    if params["arguments"].get("include_screenshot"):
                        content.append({"type": "image", "data": "ZmFrZV9qcGVn", "mimeType": "image/jpeg"})
                    # Return via SSE event-stream format to test SSE parser too!
                    sse_body = "event: message\ndata: " + json.dumps(
                        {"jsonrpc": "2.0", "id": rpc_id, "result": {"content": content}}
                    ) + "\n\n"
                    return httpx.Response(
                        200,
                        headers={"Content-Type": "text/event-stream"},
                        text=sse_body,
                    )

                return httpx.Response(
                    200,
                    headers={"Content-Type": "application/json"},
                    json={
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "result": {"content": [{"type": "text", "text": f"OK:{tname}"}]},
                    },
                )

            return httpx.Response(400, json={"error": "unknown"})

        return httpx.MockTransport(handler)

    async def test_end_to_end_observe_drag_and_security_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            audit_file = Path(tmpdir) / "audit.jsonl"
            holder = {"dump": SAMPLE_HOME_DUMP}
            calls: list[dict] = []

            transport = self._build_mock_transport(holder, calls)
            http_client = httpx.AsyncClient(transport=transport)

            cfg = GatewayConfig()
            cfg.arc_mcp = ArcMcpConfig(url="https://tunnel.example/mcp", bearer_token="secret-123")
            cfg.guardrails = GuardrailsConfig(audit_log_path=str(audit_file))

            driver = ArcMcpDriver(cfg.arc_mcp, http_client=http_client)
            svc = PhoneGatewayService(
                cfg,
                driver=driver,
                humanizer=Humanizer(cfg.humanizer, rng=random.Random(7)),
                guardrails=SecurityGuardrails(cfg.guardrails),
            )

            # 1. Observe desktop & auto-discover `android_vivo_` slug prefix
            obs = await svc.observe(include_screenshot=True)
            self.assertFalse(obs.blocked)
            self.assertEqual(obs.screenshot_base64, "ZmFrZV9qcGVn")
            self.assertIn("com.bbk.launcher2", obs.summary_text)
            self.assertIn("node_101", obs.summary_text)

            # 2. Drag icon node_101 ('设置') to empty normalized grid slot (750, 650)
            drag_msg = await svc.drag(from_node_id="node_101", to_x=750, to_y=650)
            self.assertIn("已完成三段式拖拽", drag_msg)
            self.assertEqual(calls[-1]["name"], "android_vivo_custom_gesture")
            sent_path = calls[-1]["arguments"]["paths"][0]
            self.assertGreaterEqual(len(sent_path), 15)

            # 3. Auto-locate focused EditText and type Chinese text
            type_msg = await svc.type_text("壁纸与主题")
            self.assertIn("node_103", type_msg)
            self.assertEqual(calls[-1]["name"], "android_vivo_type_append_text")
            self.assertEqual(calls[-1]["arguments"]["text"], "壁纸与主题")

            # 4. Secondary sensitive action ('删除' button node_104) requires single-step user confirmation
            first_del = await svc.tap(node_id="node_104")
            self.assertIn("[安全拦截:CONFIRM_REQUIRED]", first_del)
            # Extract GATE-XXXX fingerprint
            fp_start = first_del.index("GATE-")
            fingerprint = first_del[fp_start : fp_start + 15]

            await svc.human_gate(
                mode="confirm_action",
                target_fingerprint=fingerprint,
                user_reply_summary="用户确认同意删除该桌面快捷方式",
            )
            second_del = await svc.tap(node_id="node_104")
            self.assertIn("已拟人点击", second_del)

            # Single-use token is consumed: tapping '删除' a third time blocks again!
            third_del = await svc.tap(node_id="node_104")
            self.assertIn("[安全拦截:CONFIRM_REQUIRED]", third_del)

            # 5. Blocked app (Alipay): redacts screenshot & blocks gestures, allows HOME escape
            holder["dump"] = SAMPLE_ALIPAY_DUMP
            alipay_obs = await svc.observe(include_screenshot=True)
            self.assertTrue(alipay_obs.blocked)
            self.assertIsNone(alipay_obs.screenshot_base64)
            self.assertNotIn("88888", alipay_obs.summary_text)

            blocked_tap = await svc.tap(x=500, y=500)
            self.assertIn("[安全拦截:BLOCKED_PACKAGE]", blocked_tap)

            blocked_open = await svc.system_action("OPEN_APP", app_name="com.eg.android.AlipayGphone")
            self.assertIn("[安全拦截:BLOCKED_PACKAGE]", blocked_open)

            home_escape = await svc.system_action("HOME")
            self.assertIn("已执行系统动作 HOME", home_escape)

            # 6. Critical payment screen inside allowed app (Meituan cashier): non-bypassable hard block
            holder["dump"] = SAMPLE_PAYMENT_DIALOG_DUMP
            pay_tap = await svc.tap(node_id="node_501")
            self.assertIn("[安全拦截:CRITICAL_UI]", pay_tap)

            # Verify MCP JSON-RPC 2.0 dispatcher (initialize, notifications, tools/list, tools/call)
            holder["dump"] = SAMPLE_HOME_DUMP
            dispatcher = MusePhoneMcpDispatcher(svc)

            init_res = await dispatcher.handle_jsonrpc(
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
            )
            self.assertIsNotNone(init_res)
            self.assertEqual(init_res["result"]["protocolVersion"], "2024-11-05")

            notif_res = await dispatcher.handle_jsonrpc(
                {"jsonrpc": "2.0", "method": "notifications/initialized"}
            )
            self.assertIsNone(notif_res)

            tools_res = await dispatcher.handle_jsonrpc(
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
            )
            exposed_names = [t["name"] for t in tools_res["result"]["tools"]]
            self.assertEqual(
                exposed_names,
                [
                    "phone_observe",
                    "phone_tap",
                    "phone_long_press",
                    "phone_drag",
                    "phone_swipe",
                    "phone_type",
                    "phone_system",
                    "phone_human_gate",
                ],
            )

            call_obs = await dispatcher.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "phone_observe", "arguments": {"include_screenshot": True}},
                }
            )
            self.assertFalse(call_obs["result"]["isError"])
            self.assertEqual(len(call_obs["result"]["content"]), 2)
            self.assertEqual(call_obs["result"]["content"][1]["type"], "image")

            # Verify audit log recorded all actions
            audit_lines = audit_file.read_text(encoding="utf-8").strip().splitlines()
            self.assertGreaterEqual(len(audit_lines), 10)

            await svc.close()
            await http_client.aclose()


if __name__ == "__main__":
    unittest.main()
