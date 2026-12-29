"""Typed domain models for screen observation, UI nodes, bounds, and gesture paths."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Bounds:
    """Physical pixel bounding box on the Android screen."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def center_x(self) -> float:
        return (self.left + self.right) / 2.0

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2.0

    @classmethod
    def parse(cls, raw: str) -> Bounds | None:
        """Parse 'left,top,right,bottom' or '[left,top][right,bottom]'."""
        cleaned = raw.strip()
        if not cleaned or cleaned == "-":
            return None
        if cleaned.startswith("[") and "][" in cleaned:
            cleaned = cleaned.replace("][", ",").strip("[]")
        parts = [p.strip() for p in cleaned.split(",")]
        if len(parts) != 4:
            return None
        try:
            left, top, right, bottom = (int(float(p)) for p in parts)
        except ValueError:
            return None
        if right < left:
            left, right = right, left
        if bottom < top:
            top, bottom = bottom, top
        return cls(left=left, top=top, right=right, bottom=bottom)

    def to_str(self) -> str:
        return f"{self.left},{self.top},{self.right},{self.bottom}"


@dataclass(frozen=True)
class UiNode:
    """Single accessibility UI element parsed from the device screen."""

    node_id: str
    class_name: str = ""
    text: str = ""
    desc: str = ""
    res_id: str = ""
    bounds: Bounds | None = None
    flags: tuple[str, ...] = ()

    @property
    def is_clickable(self) -> bool:
        return "clk" in self.flags or "clickable" in self.flags

    @property
    def is_long_clickable(self) -> bool:
        return "lclk" in self.flags or "long_clickable" in self.flags

    @property
    def is_editable(self) -> bool:
        return (
            "edt" in self.flags
            or "editable" in self.flags
            or "EditText" in self.class_name
        )

    @property
    def is_password(self) -> bool:
        return "pwd" in self.flags or "password" in self.flags

    @property
    def is_offscreen(self) -> bool:
        return "off" in self.flags or "offscreen" in self.flags

    @property
    def display_label(self) -> str:
        parts = [p for p in (self.text, self.desc) if p and p != "-"]
        return " / ".join(parts)

    def normalized_center(self, screen_w: int, screen_h: int) -> tuple[int, int] | None:
        if not self.bounds or screen_w <= 0 or screen_h <= 0:
            return None
        nx = int(round(self.bounds.center_x / screen_w * 1000))
        ny = int(round(self.bounds.center_y / screen_h * 1000))
        return (max(0, min(1000, nx)), max(0, min(1000, ny)))


@dataclass
class ScreenState:
    """Normalized snapshot of the phone's current foreground screen."""

    width: int = 1080
    height: int = 2400
    density: int = 420
    orientation: str = "portrait"
    foreground_package: str = ""
    window_title: str = ""
    activity: str = ""
    nodes: list[UiNode] = field(default_factory=list)
    raw_text: str = ""
    screenshot_base64: str | None = None
    screenshot_mime_type: str = "image/jpeg"

    def find_node(self, node_id: str) -> UiNode | None:
        target = node_id.strip()
        for node in self.nodes:
            if node.node_id == target:
                return node
        return None


@dataclass(frozen=True)
class GesturePoint:
    """Single timestamped touch coordinate (milliseconds since gesture start)."""

    x: int
    y: int
    time: int

    def to_dict(self) -> dict[str, int]:
        return {"x": int(self.x), "y": int(self.y), "time": int(self.time)}


@dataclass
class GatewayActionResult:
    """Structured result returned by driver operations."""

    ok: bool
    message: str
    details: dict[str, Any] = field(default_factory=dict)
