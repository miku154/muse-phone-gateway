"""Phase 2 Driver Stub: Reverse WebSocket connection from custom MuseHand Kotlin APK.

Reserved so Muse's cloud MCP tool surface stays 100% unchanged when migrating from
Phase 1 (ARC MCP FOSS APK) to Phase 2 (lightweight private-package MuseHand APK).
"""

from __future__ import annotations

from typing import Sequence

from muse_phone.drivers.base import PhoneDriver
from muse_phone.models import GatewayActionResult, GesturePoint, ScreenState


class MuseHandReverseWsDriver(PhoneDriver):
    """Placeholder adapter for Phase 2 reverse-WebSocket mobile daemon."""

    async def get_screen_state(
        self,
        include_screenshot: bool = True,
        annotate: bool = True,
    ) -> ScreenState:
        raise NotImplementedError("Phase 2 MuseHand WebSocket 驱动尚未启用，当前请在配置中使用 driver: 'arc_mcp'")

    async def execute_gesture(
        self,
        path: Sequence[GesturePoint],
    ) -> GatewayActionResult:
        raise NotImplementedError("Phase 2 MuseHand WebSocket 驱动尚未启用")

    async def input_text(
        self,
        text: str,
        node_id: str,
        clear_first: bool = False,
    ) -> GatewayActionResult:
        raise NotImplementedError("Phase 2 MuseHand WebSocket 驱动尚未启用")

    async def system_action(
        self,
        action: str,
        package_id: str | None = None,
    ) -> GatewayActionResult:
        raise NotImplementedError("Phase 2 MuseHand WebSocket 驱动尚未启用")
