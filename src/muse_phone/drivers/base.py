"""Abstract PhoneDriver interface decoupling cloud gateway tools from mobile transport."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

from muse_phone.models import GatewayActionResult, GesturePoint, ScreenState


class PhoneDriver(ABC):
    """Unified contract for Android device observation and touch/text execution."""

    @abstractmethod
    async def get_screen_state(
        self,
        include_screenshot: bool = True,
        annotate: bool = True,
    ) -> ScreenState:
        """Capture current UI hierarchy, foreground package metadata, and optional annotated screenshot."""

    @abstractmethod
    async def execute_gesture(
        self,
        path: Sequence[GesturePoint],
    ) -> GatewayActionResult:
        """Execute a single-finger timestamped coordinate trajectory."""

    @abstractmethod
    async def input_text(
        self,
        text: str,
        node_id: str,
        clear_first: bool = False,
    ) -> GatewayActionResult:
        """Write Unicode (Chinese/English) text into an input node."""

    @abstractmethod
    async def system_action(
        self,
        action: str,
        package_id: str | None = None,
    ) -> GatewayActionResult:
        """Trigger system navigation keys (HOME, BACK, RECENTS, DISMISS_KEYBOARD) or launch an app."""

    async def close(self) -> None:
        """Release underlying network clients if needed."""
        return None
