"""Two-tier security guardrails and append-only JSONL audit logger.

Security Tiers:
1. BLOCKED_PACKAGE (Hard Block): Banking, payment, wallet, password keyboard, APK installer.
   - Screen contents & screenshots are redacted on `phone_observe`.
   - All touch/input tools are denied; only `phone_system(HOME/BACK)` is permitted to exit.
2. CRITICAL_UI (Hard Block, Non-Bypassable): Password entry, fingerprint prompt, payment confirmation.
   - Cannot be bypassed by any MCP tool; requires the human owner to operate the phone directly.
3. CONFIRM_ACTION (Single-Step Human Gate): Tapping '发送', '删除', '卸载', '提交订单', etc.
   - Blocked on first attempt; requires Muse to ask the user in chat and pass explicit confirmation.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from muse_phone.config import GuardrailsConfig
from muse_phone.models import ScreenState, UiNode


@dataclass(frozen=True)
class GuardVerdict:
    allowed: bool
    tier: str  # "ALLOW" | "BLOCKED_PACKAGE" | "CRITICAL_UI" | "CONFIRM_REQUIRED"
    reason: str = ""
    target_fingerprint: str = ""


class SecurityGuardrails:
    """Enforces package blacklists, payment/password circuit breakers, and audit logging."""

    def __init__(self, config: GuardrailsConfig | None = None) -> None:
        self.cfg = config or GuardrailsConfig()
        self._approved_fingerprints: dict[str, float] = {}  # fingerprint -> expiry_epoch

    def resolve_app_package(self, app_name_or_pkg: str) -> str:
        """Map friendly Chinese app alias (e.g. '微信', '设置') to Android package ID."""
        cleaned = app_name_or_pkg.strip()
        if cleaned in self.cfg.app_aliases:
            return self.cfg.app_aliases[cleaned]
        lower_map = {k.lower(): v for k, v in self.cfg.app_aliases.items()}
        if cleaned.lower() in lower_map:
            return lower_map[cleaned.lower()]
        return cleaned

    def is_package_blocked(self, package_id: str) -> tuple[bool, str]:
        """Check whether an Android package ID is forbidden."""
        pkg = package_id.strip()
        if not pkg:
            return False, ""
        pkg_lower = pkg.lower()
        for exact in self.cfg.blocked_packages:
            if pkg_lower == exact.lower():
                return True, f"应用包名 `{pkg}` 位于金融/支付/系统安全禁入黑名单中"
        for kw in self.cfg.blocked_package_keywords:
            if kw.lower() in pkg_lower:
                return True, f"应用包名 `{pkg}` 命中敏感关键词 `{kw}`"
        return False, ""

    def inspect_screen(self, screen: ScreenState) -> GuardVerdict:
        """Inspect a screen snapshot for blocked foreground apps or critical payment/password prompts."""
        blocked, pkg_reason = self.is_package_blocked(screen.foreground_package)
        if blocked:
            return GuardVerdict(
                allowed=False,
                tier="BLOCKED_PACKAGE",
                reason=f"{pkg_reason}。画面与控件已自动脱敏屏蔽，仅允许调用 phone_system(action='HOME' 或 'BACK') 退出当前页面。",
            )

        # Check visible nodes for password input fields or critical payment triggers
        for node in screen.nodes:
            if node.is_offscreen:
                continue
            if node.is_password:
                return GuardVerdict(
                    allowed=False,
                    tier="CRITICAL_UI",
                    reason=f"检测到密码输入框 (node_id={node.node_id})，触发一级安全红线，禁止 AI 触控或输入，请请求机主本人操作手机。",
                )
            combined = f"{node.text} {node.desc}".strip()
            for kw in self.cfg.critical_ui_keywords:
                if kw and kw in combined:
                    return GuardVerdict(
                        allowed=False,
                        tier="CRITICAL_UI",
                        reason=f"当前屏幕包含一级高危支付/密码元素「{kw}」，网关已自动熔断锁定，请调用 phone_request_human 交由机主本人完成。",
                    )

        return GuardVerdict(allowed=True, tier="ALLOW")

    def check_action(
        self,
        action_name: str,
        screen: ScreenState | None,
        target_node: UiNode | None = None,
        extra_context: str = "",
    ) -> GuardVerdict:
        """Validate a mutating gesture or text input before sending it to the phone."""
        if screen is not None:
            screen_verdict = self.inspect_screen(screen)
            if not screen_verdict.allowed:
                return screen_verdict

        if target_node is not None:
            if target_node.is_password:
                return GuardVerdict(
                    allowed=False,
                    tier="CRITICAL_UI",
                    reason="禁止向密码框输入或点击密码控件，请交由机主本人操作。",
                )

            label = target_node.display_label
            for crit_kw in self.cfg.critical_ui_keywords:
                if crit_kw and crit_kw in label:
                    return GuardVerdict(
                        allowed=False,
                        tier="CRITICAL_UI",
                        reason=f"目标控件包含一级红线词「{crit_kw}」，硬件级不可绕过，请交由机主本人操作。",
                    )

            for confirm_kw in self.cfg.confirm_action_keywords:
                if confirm_kw and confirm_kw in label:
                    fp = self._make_fingerprint(
                        screen.foreground_package if screen else "",
                        action_name,
                        target_node.node_id,
                        label,
                    )
                    if self._consume_approval_if_valid(fp):
                        return GuardVerdict(
                            allowed=True,
                            tier="ALLOW",
                            reason=f"已消费人工确认授权放行敏感控件「{label}」",
                            target_fingerprint=fp,
                        )
                    return GuardVerdict(
                        allowed=False,
                        tier="CONFIRM_REQUIRED",
                        reason=(
                            f"目标控件「{label}」(node_id={target_node.node_id}) 命中二级敏感动作词「{confirm_kw}」。"
                            f"请先在聊天中向用户明确说明将要执行的操作与内容；"
                            f"获得用户明确同意后，调用 phone_confirm_gate(target_fingerprint='{fp}', user_reply_summary='...') 解锁单次执行。"
                        ),
                        target_fingerprint=fp,
                    )

        return GuardVerdict(allowed=True, tier="ALLOW", reason=extra_context)

    def grant_single_step_approval(
        self,
        target_fingerprint: str,
        user_reply_summary: str,
        ttl_seconds: float = 120.0,
    ) -> None:
        """Record an explicit user confirmation for one specific pending sensitive target."""
        fp = target_fingerprint.strip()
        if not fp:
            raise ValueError("target_fingerprint 不能为空")
        if not user_reply_summary or len(user_reply_summary.strip()) < 2:
            raise ValueError("必须如实记录用户的确认回复摘要 (user_reply_summary)")
        self._approved_fingerprints[fp] = time.time() + ttl_seconds

    def _consume_approval_if_valid(self, fingerprint: str) -> bool:
        now = time.time()
        # Clean up expired entries
        expired = [k for k, exp in self._approved_fingerprints.items() if exp < now]
        for k in expired:
            self._approved_fingerprints.pop(k, None)

        exp = self._approved_fingerprints.pop(fingerprint, None)
        return exp is not None and exp >= now

    @staticmethod
    def _make_fingerprint(pkg: str, action: str, node_id: str, label: str) -> str:
        raw = f"{pkg}|{action}|{node_id}|{label}"
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10].upper()
        return f"GATE-{digest}"

    def record_audit(
        self,
        tool_name: str,
        params: dict[str, Any],
        verdict: GuardVerdict,
        foreground_package: str = "",
        resolved_details: dict[str, Any] | None = None,
    ) -> None:
        """Append structured action record to local JSONL audit file."""
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "tool": tool_name,
            "foreground_pkg": foreground_package,
            "verdict": verdict.tier,
            "allowed": verdict.allowed,
            "reason": verdict.reason,
            "params": params,
            "resolved": resolved_details or {},
        }
        try:
            log_path = Path(self.cfg.audit_log_path)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            # Never crash gateway execution if filesystem is read-only, though normally writable
            pass
