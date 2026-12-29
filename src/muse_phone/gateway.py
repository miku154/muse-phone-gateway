"""Core orchestration service connecting MCP tools, SecurityGuardrails, Humanizer, and PhoneDriver."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from muse_phone.config import GatewayConfig
from muse_phone.drivers.arc_mcp import ArcMcpDriver
from muse_phone.drivers.base import PhoneDriver
from muse_phone.drivers.ws_reverse import MuseHandReverseWsDriver
from muse_phone.guardrails import GuardVerdict, SecurityGuardrails
from muse_phone.humanizer import Humanizer
from muse_phone.models import GesturePoint, ScreenState, UiNode


@dataclass
class ObservationPayload:
    """Formatted observation returned by phone_observe."""

    summary_text: str
    screenshot_base64: str | None = None
    screenshot_mime_type: str = "image/jpeg"
    blocked: bool = False


class PhoneGatewayService:
    """High-level safe & humanized phone operations exposed to Muse."""

    def __init__(
        self,
        config: GatewayConfig,
        driver: PhoneDriver | None = None,
        humanizer: Humanizer | None = None,
        guardrails: SecurityGuardrails | None = None,
    ) -> None:
        self.cfg = config
        self.driver = driver or self._build_driver(config)
        self.humanizer = humanizer or Humanizer(config.humanizer)
        self.guardrails = guardrails or SecurityGuardrails(config.guardrails)
        self._last_screen: ScreenState | None = None

    @staticmethod
    def _build_driver(config: GatewayConfig) -> PhoneDriver:
        kind = config.driver.strip().lower()
        if kind == "arc_mcp":
            return ArcMcpDriver(config.arc_mcp)
        if kind in ("ws_reverse", "muse_hand"):
            return MuseHandReverseWsDriver()
        raise ValueError(f"未知驱动类型: {config.driver}")

    async def close(self) -> None:
        await self.driver.close()

    async def observe(
        self,
        include_screenshot: bool = True,
        interactive_only: bool = False,
    ) -> ObservationPayload:
        """Capture screen state, run security inspection, and format compact node summary."""
        screen = await self.driver.get_screen_state(
            include_screenshot=include_screenshot,
            annotate=True,
        )
        self._last_screen = screen
        verdict = self.guardrails.inspect_screen(screen)
        self.guardrails.record_audit(
            tool_name="phone_observe",
            params={
                "include_screenshot": include_screenshot,
                "interactive_only": interactive_only,
            },
            verdict=verdict,
            foreground_package=screen.foreground_package,
            resolved_details={"node_count": len(screen.nodes)},
        )

        if verdict.tier == "BLOCKED_PACKAGE":
            return ObservationPayload(
                summary_text=(
                    f"[安全网关已拦截画面]\n"
                    f"前台应用: {screen.foreground_package}\n"
                    f"原因: {verdict.reason}"
                ),
                screenshot_base64=None,
                blocked=True,
            )

        summary = self._format_screen_summary(
            screen=screen,
            verdict=verdict,
            interactive_only=interactive_only,
        )
        return ObservationPayload(
            summary_text=summary,
            screenshot_base64=screen.screenshot_base64 if include_screenshot else None,
            screenshot_mime_type=screen.screenshot_mime_type,
            blocked=not verdict.allowed,
        )

    async def tap(
        self,
        node_id: str | None = None,
        x: float | None = None,
        y: float | None = None,
    ) -> str:
        """Humanized tap on a UI node_id (preferred) or 0..1000 normalized (x, y)."""
        screen = await self._refresh_lightweight_screen()
        px, py, target_node, target_desc = self._resolve_point(
            screen=screen,
            node_id=node_id,
            norm_x=x,
            norm_y=y,
        )
        verdict = self.guardrails.check_action(
            action_name="phone_tap",
            screen=screen,
            target_node=target_node,
        )
        path = self.humanizer.build_tap_path(px, py, screen.width, screen.height)
        self.guardrails.record_audit(
            tool_name="phone_tap",
            params={"node_id": node_id, "x": x, "y": y},
            verdict=verdict,
            foreground_package=screen.foreground_package,
            resolved_details={"pixel": [px, py], "duration_ms": path[-1].time},
        )
        if not verdict.allowed:
            return f"[安全拦截:{verdict.tier}] {verdict.reason}"

        res = await self.driver.execute_gesture(path)
        return (
            f"已拟人点击 {target_desc} -> 实际落点=({px}, {py})px, "
            f"按压={path[-1].time}ms。({res.message})"
        )

    async def long_press(
        self,
        node_id: str | None = None,
        x: float | None = None,
        y: float | None = None,
        duration_ms: int = 720,
    ) -> str:
        """Humanized stationary long-press with physiological micro-tremor."""
        screen = await self._refresh_lightweight_screen()
        px, py, target_node, target_desc = self._resolve_point(
            screen=screen,
            node_id=node_id,
            norm_x=x,
            norm_y=y,
        )
        verdict = self.guardrails.check_action(
            action_name="phone_long_press",
            screen=screen,
            target_node=target_node,
        )
        path = self.humanizer.build_long_press_path(
            px,
            py,
            screen.width,
            screen.height,
            duration_ms=duration_ms,
        )
        self.guardrails.record_audit(
            tool_name="phone_long_press",
            params={"node_id": node_id, "x": x, "y": y, "duration_ms": duration_ms},
            verdict=verdict,
            foreground_package=screen.foreground_package,
            resolved_details={"pixel": [px, py], "actual_duration_ms": path[-1].time},
        )
        if not verdict.allowed:
            return f"[安全拦截:{verdict.tier}] {verdict.reason}"

        res = await self.driver.execute_gesture(path)
        return (
            f"已拟人长按 {target_desc} -> 位置=({px}, {py})px, "
            f"持续={path[-1].time}ms。({res.message})"
        )

    async def drag(
        self,
        from_node_id: str | None = None,
        from_x: float | None = None,
        from_y: float | None = None,
        to_node_id: str | None = None,
        to_x: float | None = None,
        to_y: float | None = None,
        hold_ms: int = 650,
    ) -> str:
        """Three-phase desktop icon / widget drag: stationary hold -> Bezier move -> grid settle."""
        screen = await self._refresh_lightweight_screen()
        sx, sy, src_node, src_desc = self._resolve_point(
            screen=screen,
            node_id=from_node_id,
            norm_x=from_x,
            norm_y=from_y,
            param_prefix="起点(from)",
        )
        ex, ey, dst_node, dst_desc = self._resolve_point(
            screen=screen,
            node_id=to_node_id,
            norm_x=to_x,
            norm_y=to_y,
            param_prefix="终点(to)",
        )
        verdict = self.guardrails.check_action(
            action_name="phone_drag",
            screen=screen,
            target_node=src_node or dst_node,
        )
        path = self.humanizer.build_drag_icon_path(
            start_x=sx,
            start_y=sy,
            end_x=ex,
            end_y=ey,
            screen_w=screen.width,
            screen_h=screen.height,
            hold_ms=hold_ms,
        )
        self.guardrails.record_audit(
            tool_name="phone_drag",
            params={
                "from_node_id": from_node_id,
                "from_x": from_x,
                "from_y": from_y,
                "to_node_id": to_node_id,
                "to_x": to_x,
                "to_y": to_y,
                "hold_ms": hold_ms,
            },
            verdict=verdict,
            foreground_package=screen.foreground_package,
            resolved_details={
                "start_px": [sx, sy],
                "end_px": [ex, ey],
                "points": len(path),
                "total_ms": path[-1].time,
            },
        )
        if not verdict.allowed:
            return f"[安全拦截:{verdict.tier}] {verdict.reason}"

        res = await self.driver.execute_gesture(path)
        return (
            f"已完成三段式拖拽: 从 {src_desc}({sx},{sy}) 拖至 {dst_desc}({ex},{ey}), "
            f"轨迹点数={len(path)}, 总耗时={path[-1].time}ms。建议调用 phone_observe 验证图标新位置。({res.message})"
        )

    async def swipe(
        self,
        direction: str | None = None,
        start_x: float | None = None,
        start_y: float | None = None,
        end_x: float | None = None,
        end_y: float | None = None,
        speed: str = "normal",
    ) -> str:
        """Curved Bezier swipe by direction ('up'/'down'/'left'/'right') or 0..1000 endpoints."""
        screen = await self._refresh_lightweight_screen()
        verdict = self.guardrails.check_action(
            action_name="phone_swipe",
            screen=screen,
        )
        if direction:
            sx, sy, ex, ey = self.humanizer.directional_endpoints(
                direction,
                screen.width,
                screen.height,
            )
            desc = f"方向={direction}"
        elif None not in (start_x, start_y, end_x, end_y):
            sx, sy = self.humanizer.norm_to_pixel(
                float(start_x),  # type: ignore[arg-type]
                float(start_y),  # type: ignore[arg-type]
                screen.width,
                screen.height,
            )
            ex, ey = self.humanizer.norm_to_pixel(
                float(end_x),  # type: ignore[arg-type]
                float(end_y),  # type: ignore[arg-type]
                screen.width,
                screen.height,
            )
            desc = f"({start_x},{start_y})->({end_x},{end_y})"
        else:
            raise ValueError("请提供 direction ('up'/'down'/'left'/'right') 或完整的 start_x/start_y/end_x/end_y")

        path = self.humanizer.build_swipe_path(
            start_x=sx,
            start_y=sy,
            end_x=ex,
            end_y=ey,
            screen_w=screen.width,
            screen_h=screen.height,
            speed=speed,
        )
        self.guardrails.record_audit(
            tool_name="phone_swipe",
            params={
                "direction": direction,
                "start_x": start_x,
                "start_y": start_y,
                "end_x": end_x,
                "end_y": end_y,
                "speed": speed,
            },
            verdict=verdict,
            foreground_package=screen.foreground_package,
            resolved_details={
                "start_px": [sx, sy],
                "end_px": [ex, ey],
                "duration_ms": path[-1].time,
            },
        )
        if not verdict.allowed:
            return f"[安全拦截:{verdict.tier}] {verdict.reason}"

        res = await self.driver.execute_gesture(path)
        return (
            f"已执行贝塞尔弧线滑动 ({desc}): ({sx},{sy})->({ex},{ey})px, "
            f"耗时={path[-1].time}ms。({res.message})"
        )

    async def type_text(
        self,
        text: str,
        node_id: str | None = None,
        clear_first: bool = False,
    ) -> str:
        """Input Chinese/English text into target editable node."""
        if not text:
            raise ValueError("输入文本 text 不能为空")

        screen = await self._refresh_lightweight_screen()
        target_node = self._resolve_editable_node(screen, node_id)
        verdict = self.guardrails.check_action(
            action_name="phone_type",
            screen=screen,
            target_node=target_node,
        )
        self.guardrails.record_audit(
            tool_name="phone_type",
            params={
                "node_id": target_node.node_id,
                "clear_first": clear_first,
                "text_preview": text[:24] + ("..." if len(text) > 24 else ""),
                "text_len": len(text),
            },
            verdict=verdict,
            foreground_package=screen.foreground_package,
        )
        if not verdict.allowed:
            return f"[安全拦截:{verdict.tier}] {verdict.reason}"

        res = await self.driver.input_text(
            text=text,
            node_id=target_node.node_id,
            clear_first=clear_first,
        )
        return f"已在输入框 [{target_node.node_id}] 写入文本（共 {len(text)} 字）。({res.message})"

    async def system_action(
        self,
        action: str,
        app_name: str | None = None,
    ) -> str:
        """Perform system navigation or launch a whitelisted/non-blocked app."""
        act = action.strip().upper()
        resolved_pkg: str | None = None

        if act == "OPEN_APP":
            if not app_name:
                raise ValueError("action='OPEN_APP' 时必须传入 app_name（如 '设置'、'微信' 或具体包名）")
            resolved_pkg = self.guardrails.resolve_app_package(app_name)
            blocked, reason = self.guardrails.is_package_blocked(resolved_pkg)
            verdict = (
                GuardVerdict(allowed=False, tier="BLOCKED_PACKAGE", reason=reason)
                if blocked
                else GuardVerdict(allowed=True, tier="ALLOW")
            )
            self.guardrails.record_audit(
                tool_name="phone_system",
                params={"action": act, "app_name": app_name},
                verdict=verdict,
                resolved_details={"package_id": resolved_pkg},
            )
            if not verdict.allowed:
                return f"[安全拦截:{verdict.tier}] 禁止启动受保护应用 `{resolved_pkg}`：{verdict.reason}"
        else:
            # HOME / BACK / RECENTS / DISMISS_KEYBOARD are always safe escape actions
            verdict = GuardVerdict(allowed=True, tier="ALLOW")
            self.guardrails.record_audit(
                tool_name="phone_system",
                params={"action": act},
                verdict=verdict,
            )

        res = await self.driver.system_action(act, package_id=resolved_pkg)
        target_info = f" ({app_name} -> {resolved_pkg})" if resolved_pkg else ""
        return f"已执行系统动作 {act}{target_info}。({res.message})"

    async def human_gate(
        self,
        mode: str = "request_help",
        reason: str = "",
        target_fingerprint: str = "",
        user_reply_summary: str = "",
    ) -> str:
        """Request human takeover or record user confirmation for a secondary sensitive action."""
        m = mode.strip().lower()
        fg_pkg = self._last_screen.foreground_package if self._last_screen else ""

        if m == "confirm_action":
            self.guardrails.grant_single_step_approval(
                target_fingerprint=target_fingerprint,
                user_reply_summary=user_reply_summary,
            )
            verdict = GuardVerdict(
                allowed=True,
                tier="ALLOW",
                reason=f"用户已确认敏感操作 ({user_reply_summary})",
                target_fingerprint=target_fingerprint,
            )
            self.guardrails.record_audit(
                tool_name="phone_human_gate",
                params={
                    "mode": m,
                    "target_fingerprint": target_fingerprint,
                    "user_reply_summary": user_reply_summary,
                },
                verdict=verdict,
                foreground_package=fg_pkg,
            )
            return (
                f"已登记用户确认授权 `{target_fingerprint}`（有效期 120 秒，仅限单次使用）。"
                f"现在可以重新调用刚才被拦截的操作。"
            )

        # Default: request_help (suspend & notify human owner)
        verdict = GuardVerdict(
            allowed=True,
            tier="ALLOW",
            reason=f"AI 主动挂起请求人工协助: {reason}",
        )
        self.guardrails.record_audit(
            tool_name="phone_human_gate",
            params={"mode": "request_help", "reason": reason},
            verdict=verdict,
            foreground_package=fg_pkg,
        )
        return (
            f"[已挂起等待机主协助] 原因: {reason or '需要人工处理锁屏/密码/验证码/确认'}。"
            f"请在对话中告知用户，待用户处理完毕后再调用 phone_observe 继续。"
        )

    async def _refresh_lightweight_screen(self) -> ScreenState:
        """Fetch fast text-only screen state (<100ms) right before executing an action."""
        screen = await self.driver.get_screen_state(
            include_screenshot=False,
            annotate=False,
        )
        self._last_screen = screen
        return screen

    def _resolve_point(
        self,
        screen: ScreenState,
        node_id: str | None,
        norm_x: float | None,
        norm_y: float | None,
        param_prefix: str = "目标",
    ) -> tuple[int, int, UiNode | None, str]:
        if node_id:
            node = screen.find_node(node_id)
            if node is None:
                raise ValueError(
                    f"未在当前屏幕找到 {param_prefix} node_id='{node_id}'（界面可能已刷新，请先重新调用 phone_observe 获取最新节点）"
                )
            if node.bounds is None:
                raise ValueError(f"节点 '{node_id}' 缺少坐标边界 bounds，请改用归一化坐标 x, y")
            px, py = self.humanizer.pick_point_in_bounds(
                node.bounds,
                screen.width,
                screen.height,
            )
            label = node.display_label or node.class_name or node.node_id
            return px, py, node, f"[{node.node_id}「{label}」]"

        if norm_x is not None and norm_y is not None:
            px, py = self.humanizer.norm_to_pixel(
                norm_x,
                norm_y,
                screen.width,
                screen.height,
                apply_jitter=True,
            )
            # Best-effort check if coordinate lands inside a known clickable/sensitive node
            hit_node = self._find_deepest_node_at(screen, px, py)
            return px, py, hit_node, f"归一化坐标({norm_x}, {norm_y})"

        raise ValueError(f"请提供 {param_prefix} 的 node_id 或 0~1000 归一化坐标 (x, y)")

    @staticmethod
    def _find_deepest_node_at(screen: ScreenState, px: int, py: int) -> UiNode | None:
        candidates: list[tuple[int, UiNode]] = []
        for node in screen.nodes:
            b = node.bounds
            if b and b.left <= px <= b.right and b.top <= py <= b.bottom:
                area = max(1, b.width * b.height)
                candidates.append((area, node))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        return candidates[0][1]

    @staticmethod
    def _resolve_editable_node(screen: ScreenState, node_id: str | None) -> UiNode:
        if node_id:
            node = screen.find_node(node_id)
            if node is None:
                raise ValueError(
                    f"未找到输入框 node_id='{node_id}'，请先调用 phone_observe 确认当前屏幕最新的输入框 ID"
                )
            return node

        # Auto-detect focused editable node first
        for node in screen.nodes:
            if node.is_editable and ("foc" in node.flags or "focused" in node.flags):
                return node
        # Fallback to first visible editable node
        for node in screen.nodes:
            if node.is_editable and not node.is_offscreen:
                return node

        raise ValueError("未指定 node_id 且当前屏幕未检测到激活的输入框，请先点击输入框或传入明确的 node_id")

    @staticmethod
    def _format_screen_summary(
        screen: ScreenState,
        verdict: GuardVerdict,
        interactive_only: bool = False,
    ) -> str:
        header_lines = [
            f"屏幕分辨率: {screen.width}x{screen.height} ({screen.orientation}) | 坐标制式: x,y 取值 0~1000 归一化坐标",
            f"前台应用: {screen.foreground_package or '未知'} | 窗口标题: {screen.window_title or '-'}",
        ]
        if not verdict.allowed:
            header_lines.append(f"⚠️ 安全熔断提示 [{verdict.tier}]: {verdict.reason}")

        header_lines.append("--- 可见界面节点 (优先传 node_id 操作；拖图标到空白格时传 0~1000 归一化坐标) ---")

        rows: list[str] = []
        for node in screen.nodes:
            if node.is_offscreen:
                continue
            has_meaning = bool(
                node.display_label
                or node.is_clickable
                or node.is_long_clickable
                or node.is_editable
            )
            if not has_meaning:
                continue
            if interactive_only and not (
                node.is_clickable or node.is_long_clickable or node.is_editable
            ):
                continue

            tags: list[str] = []
            if node.is_clickable:
                tags.append("可点")
            if node.is_long_clickable:
                tags.append("可长按")
            if node.is_editable:
                tags.append("输入框")
            if node.is_password:
                tags.append("密码框")

            norm_pt = node.normalized_center(screen.width, screen.height)
            pos_str = f"({norm_pt[0]},{norm_pt[1]})" if norm_pt else "(-,-)"
            cls_short = node.class_name.split(".")[-1] if node.class_name else "View"
            label_str = f"「{node.display_label}」" if node.display_label else ""
            tag_str = f"[{','.join(tags)}]" if tags else ""
            rows.append(f"- {node.node_id} | {cls_short}{tag_str} {label_str} @ {pos_str}")

        if not rows:
            rows.append("(当前未提取到结构化文本控件，请结合附带的截图使用 0~1000 归一化坐标操作)")

        # Cap overly long lists to save context tokens
        max_rows = 120
        if len(rows) > max_rows:
            omitted = len(rows) - max_rows
            rows = rows[:max_rows] + [f"... (已省略其余 {omitted} 个次要节点，可传 interactive_only=True 仅看可交互按钮)"]

        return "\n".join(header_lines + rows)
