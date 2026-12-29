"""Humanized touch trajectory synthesizer for Android custom_gesture execution.

Generates realistic finger coordinates and monotonic timestamps:
- Truncated Gaussian target sampling within UI element bounds (avoids dead-center hits)
- Natural variable press duration & physiological micro-tremor on long-press
- Cubic Bezier curved swipes with human ease-in / ease-out velocity profiles
- Three-stage continuous drag-and-drop (hold -> Bezier glide -> grid-snap settle)
  specifically tuned for Android / vivo OriginOS home-screen icon arrangement
"""

from __future__ import annotations

import math
import random
from typing import Sequence

from muse_phone.config import HumanizerConfig
from muse_phone.models import Bounds, GesturePoint


class Humanizer:
    """Synthesizes human-like single-finger touch paths."""

    def __init__(
        self,
        config: HumanizerConfig | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.cfg = config or HumanizerConfig()
        self.rng = rng or random.Random()

    def norm_to_pixel(
        self,
        norm_x: float,
        norm_y: float,
        screen_w: int,
        screen_h: int,
        apply_jitter: bool = True,
    ) -> tuple[int, int]:
        """Convert 0..1000 normalized coordinates to physical screen pixels."""
        nx = max(0.0, min(1000.0, float(norm_x)))
        ny = max(0.0, min(1000.0, float(norm_y)))
        px = nx / 1000.0 * max(1, screen_w - 1)
        py = ny / 1000.0 * max(1, screen_h - 1)
        if apply_jitter and self.cfg.coord_jitter_px > 0:
            px += self.rng.gauss(0.0, self.cfg.coord_jitter_px)
            py += self.rng.gauss(0.0, self.cfg.coord_jitter_px)
        return self._clamp_xy(px, py, screen_w, screen_h)

    def pick_point_in_bounds(
        self,
        bounds: Bounds,
        screen_w: int,
        screen_h: int,
    ) -> tuple[int, int]:
        """Sample a natural human tap point inside a UI node's bounding box."""
        if bounds.width <= 4 or bounds.height <= 4:
            return self._clamp_xy(bounds.center_x, bounds.center_y, screen_w, screen_h)

        margin_x = bounds.width * self.cfg.bounds_safe_margin_ratio
        margin_y = bounds.height * self.cfg.bounds_safe_margin_ratio

        min_x = bounds.left + min(margin_x, bounds.width * 0.4)
        max_x = bounds.right - min(margin_x, bounds.width * 0.4)
        min_y = bounds.top + min(margin_y, bounds.height * 0.4)
        max_y = bounds.bottom - min(margin_y, bounds.height * 0.4)

        sigma_x = max(1.0, bounds.width * 0.14)
        sigma_y = max(1.0, bounds.height * 0.14)

        gx = self.rng.gauss(bounds.center_x, sigma_x)
        gy = self.rng.gauss(bounds.center_y, sigma_y)

        clamped_x = max(min_x, min(max_x, gx))
        clamped_y = max(min_y, min(max_y, gy))
        return self._clamp_xy(clamped_x, clamped_y, screen_w, screen_h)

    def build_tap_path(
        self,
        x: int,
        y: int,
        screen_w: int,
        screen_h: int,
        duration_ms: int | None = None,
    ) -> list[GesturePoint]:
        """Build a short realistic tap path with slight finger-pad roll."""
        dur = duration_ms or self.rng.randint(
            self.cfg.tap_duration_min_ms,
            self.cfg.tap_duration_max_ms,
        )
        dur = max(40, dur)
        x0, y0 = self._clamp_xy(x, y, screen_w, screen_h)
        # Subtle 0~1px roll as thumb pad lifts off capacitive glass
        x1, y1 = self._clamp_xy(
            x0 + self.rng.choice([-1, 0, 0, 1]),
            y0 + self.rng.choice([-1, 0, 0, 1]),
            screen_w,
            screen_h,
        )
        return self._sanitize_path(
            [
                GesturePoint(x=x0, y=y0, time=0),
                GesturePoint(x=x1, y=y1, time=dur),
            ],
            screen_w,
            screen_h,
        )

    def build_long_press_path(
        self,
        x: int,
        y: int,
        screen_w: int,
        screen_h: int,
        duration_ms: int = 720,
    ) -> list[GesturePoint]:
        """Build a stationary long-press with tiny physiological micro-tremor (<=1px)."""
        dur = max(450, int(duration_ms + self.rng.randint(-35, 45)))
        x0, y0 = self._clamp_xy(x, y, screen_w, screen_h)
        mid1 = dur // 3
        mid2 = (dur * 2) // 3
        points = [
            GesturePoint(x=x0, y=y0, time=0),
            GesturePoint(
                x=x0 + self.rng.choice([-1, 0, 1]),
                y=y0 + self.rng.choice([-1, 0, 1]),
                time=mid1,
            ),
            GesturePoint(
                x=x0,
                y=y0 + self.rng.choice([-1, 0, 1]),
                time=mid2,
            ),
            GesturePoint(x=x0, y=y0, time=dur),
        ]
        return self._sanitize_path(points, screen_w, screen_h)

    def build_swipe_path(
        self,
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        screen_w: int,
        screen_h: int,
        speed: str = "normal",
    ) -> list[GesturePoint]:
        """Build a curved cubic-Bezier swipe trajectory with ease-in-out timing."""
        dist = math.hypot(end_x - start_x, end_y - start_y)
        if speed == "fast":
            base_dur = int(190 + dist * 0.14)
        elif speed == "slow":
            base_dur = int(480 + dist * 0.35)
        else:
            base_dur = int(280 + dist * 0.22)
        duration_ms = max(160, base_dur + self.rng.randint(-30, 40))

        steps = max(10, min(24, int(duration_ms / 24)))
        curve_pts = self._sample_bezier_segment(
            start_x=start_x,
            start_y=start_y,
            end_x=end_x,
            end_y=end_y,
            t_start=0,
            t_end=duration_ms,
            steps=steps,
        )
        return self._sanitize_path(curve_pts, screen_w, screen_h)

    def build_drag_icon_path(
        self,
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        screen_w: int,
        screen_h: int,
        hold_ms: int | None = None,
        settle_ms: int | None = None,
    ) -> list[GesturePoint]:
        """Build a 3-phase continuous drag gesture for moving desktop icons/widgets.

        Phase 1 (0 -> hold_ms): Stationary press (<=1px tremor) to enter drag mode.
        Phase 2 (hold_ms -> hold_ms + move_ms): Smooth Bezier glide to destination.
        Phase 3 (end -> +settle_ms): Pause at target slot so launcher snaps grid/folder.
        """
        actual_hold = max(
            450,
            (hold_ms if hold_ms is not None else self.cfg.drag_hold_ms)
            + self.rng.randint(-25, 35),
        )
        dist = math.hypot(end_x - start_x, end_y - start_y)
        move_ms = int(
            max(
                self.cfg.drag_move_min_ms,
                min(self.cfg.drag_move_max_ms, 340 + dist * 0.28),
            )
            + self.rng.randint(-25, 35)
        )
        actual_settle = max(
            100,
            (settle_ms if settle_ms is not None else self.cfg.drag_settle_ms)
            + self.rng.randint(-15, 25),
        )

        sx, sy = self._clamp_xy(start_x, start_y, screen_w, screen_h)
        ex, ey = self._clamp_xy(end_x, end_y, screen_w, screen_h)

        # Phase 1: Hold in place without exceeding touchSlop
        points: list[GesturePoint] = [
            GesturePoint(x=sx, y=sy, time=0),
            GesturePoint(
                x=sx + self.rng.choice([0, 1]),
                y=sy + self.rng.choice([-1, 0]),
                time=actual_hold // 2,
            ),
            GesturePoint(x=sx, y=sy, time=actual_hold),
        ]

        # Phase 2: Smooth curved move from start to target
        glide_steps = max(12, min(26, int(move_ms / 25)))
        glide_points = self._sample_bezier_segment(
            start_x=sx,
            start_y=sy,
            end_x=ex,
            end_y=ey,
            t_start=actual_hold,
            t_end=actual_hold + move_ms,
            steps=glide_steps,
        )
        # Skip first glide point since it duplicates t=actual_hold
        points.extend(glide_points[1:])

        # Phase 3: Hold still on destination grid cell so OriginOS commits placement
        end_t = actual_hold + move_ms
        points.append(
            GesturePoint(
                x=ex,
                y=ey,
                time=end_t + actual_settle // 2,
            )
        )
        points.append(
            GesturePoint(
                x=ex,
                y=ey,
                time=end_t + actual_settle,
            )
        )
        return self._sanitize_path(points, screen_w, screen_h)

    def directional_endpoints(
        self,
        direction: str,
        screen_w: int,
        screen_h: int,
    ) -> tuple[int, int, int, int]:
        """Return natural thumb-zone start/end pixel coordinates for directional swipes."""
        d = direction.strip().lower()
        # Right-hand natural thumb zone (~54% width, slight organic variation)
        mid_x = screen_w * self.rng.uniform(0.47, 0.59)
        mid_y = screen_h * self.rng.uniform(0.46, 0.56)

        if d == "up":
            # Finger moves upward (scrolls page down)
            sx, sy = mid_x, screen_h * self.rng.uniform(0.73, 0.79)
            ex, ey = mid_x + self.rng.uniform(-28, 28), screen_h * self.rng.uniform(0.24, 0.31)
        elif d == "down":
            # Finger moves downward (scrolls page up)
            sx, sy = mid_x, screen_h * self.rng.uniform(0.26, 0.32)
            ex, ey = mid_x + self.rng.uniform(-28, 28), screen_h * self.rng.uniform(0.73, 0.79)
        elif d == "left":
            # Finger moves right-to-left (next home screen page)
            sx, sy = screen_w * self.rng.uniform(0.81, 0.87), mid_y
            ex, ey = screen_w * self.rng.uniform(0.14, 0.21), mid_y + self.rng.uniform(-22, 22)
        elif d == "right":
            # Finger moves left-to-right (previous home screen page)
            sx, sy = screen_w * self.rng.uniform(0.14, 0.21), mid_y
            ex, ey = screen_w * self.rng.uniform(0.80, 0.87), mid_y + self.rng.uniform(-22, 22)
        else:
            raise ValueError(f"Unsupported swipe direction '{direction}'. Use up/down/left/right.")

        x1, y1 = self._clamp_xy(sx, sy, screen_w, screen_h)
        x2, y2 = self._clamp_xy(ex, ey, screen_w, screen_h)
        return x1, y1, x2, y2

    def _sample_bezier_segment(
        self,
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        t_start: int,
        t_end: int,
        steps: int,
    ) -> list[GesturePoint]:
        dx = float(end_x - start_x)
        dy = float(end_y - start_y)
        dist = math.hypot(dx, dy)

        # Perpendicular unit vector for natural thumb arc
        if dist > 1.0:
            perp_x = -dy / dist
            perp_y = dx / dist
        else:
            perp_x, perp_y = 0.0, 0.0

        arc_sign = self.rng.choice([-1.0, 1.0])
        arc_mag = dist * self.cfg.curve_arc_ratio * self.rng.uniform(0.65, 1.35) * arc_sign

        c1_x = start_x + dx * 0.30 + perp_x * arc_mag
        c1_y = start_y + dy * 0.30 + perp_y * arc_mag
        c2_x = start_x + dx * 0.72 + perp_x * (arc_mag * 0.65)
        c2_y = start_y + dy * 0.72 + perp_y * (arc_mag * 0.65)

        total_dt = max(steps, t_end - t_start)
        pts: list[GesturePoint] = []

        for i in range(steps + 1):
            progress = i / steps  # linear time fraction 0..1
            # Asymmetric human ease-in-out spatial parameter u(t): faster launch, gentle landing
            u = self._human_ease(progress)
            inv = 1.0 - u
            bx = (
                (inv**3) * start_x
                + 3 * (inv**2) * u * c1_x
                + 3 * inv * (u**2) * c2_x
                + (u**3) * end_x
            )
            by = (
                (inv**3) * start_y
                + 3 * (inv**2) * u * c1_y
                + 3 * inv * (u**2) * c2_y
                + (u**3) * end_y
            )
            # Tiny 0.6px physiological noise mid-flight (zero at endpoints)
            if 0 < i < steps:
                bx += self.rng.gauss(0.0, 0.6)
                by += self.rng.gauss(0.0, 0.6)

            t_val = t_start + int(round(progress * total_dt))
            pts.append(GesturePoint(x=int(round(bx)), y=int(round(by)), time=t_val))

        return pts

    @staticmethod
    def _human_ease(t: float) -> float:
        """Smooth ease-in / stronger ease-out curve mimicking finger acceleration & deceleration."""
        t = max(0.0, min(1.0, t))
        # Quintic-ish blend: quick acceleration, smooth deceleration into target
        return 1.0 - math.pow(1.0 - t, 2.2) * (1.0 - 0.35 * t) if t > 0 else 0.0

    @staticmethod
    def _clamp_xy(x: float, y: float, screen_w: int, screen_h: int) -> tuple[int, int]:
        max_x = max(0, screen_w - 1)
        max_y = max(0, screen_h - 1)
        cx = max(0, min(max_x, int(round(x))))
        cy = max(0, min(max_y, int(round(y))))
        return cx, cy

    def _sanitize_path(
        self,
        points: Sequence[GesturePoint],
        screen_w: int,
        screen_h: int,
    ) -> list[GesturePoint]:
        """Enforce ARC MCP custom_gesture invariants: >=2 points, clamped coords, strictly increasing time."""
        if not points:
            return [
                GesturePoint(x=0, y=0, time=0),
                GesturePoint(x=0, y=0, time=60),
            ]

        cleaned: list[GesturePoint] = []
        last_time = -1
        for idx, pt in enumerate(points):
            cx, cy = self._clamp_xy(pt.x, pt.y, screen_w, screen_h)
            t = 0 if idx == 0 else max(pt.time, last_time + 1)
            cleaned.append(GesturePoint(x=cx, y=cy, time=t))
            last_time = t

        if len(cleaned) == 1:
            first = cleaned[0]
            cleaned.append(GesturePoint(x=first.x, y=first.y, time=first.time + 65))

        return cleaned
