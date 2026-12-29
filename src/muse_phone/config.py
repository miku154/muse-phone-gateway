"""Configuration loader using pure Python dataclasses + PyYAML with environment overrides."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class ArcMcpConfig:
    url: str = "http://127.0.0.1:8080/mcp"
    bearer_token: str = ""
    device_slug: str = ""
    timeout_seconds: float = 25.0
    default_typing_speed_ms: int = 55

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArcMcpConfig:
        cfg = cls()
        if "url" in data:
            cfg.url = str(data["url"])
        if "bearer_token" in data:
            cfg.bearer_token = str(data["bearer_token"] or "")
        if "device_slug" in data:
            cfg.device_slug = str(data["device_slug"] or "")
        if "timeout_seconds" in data:
            cfg.timeout_seconds = float(data["timeout_seconds"])
        if "default_typing_speed_ms" in data:
            cfg.default_typing_speed_ms = int(data["default_typing_speed_ms"])
        return cfg


@dataclass
class HumanizerConfig:
    tap_duration_min_ms: int = 65
    tap_duration_max_ms: int = 135
    bounds_safe_margin_ratio: float = 0.22
    drag_hold_ms: int = 650
    drag_move_min_ms: int = 420
    drag_move_max_ms: int = 680
    drag_settle_ms: int = 180
    curve_arc_ratio: float = 0.06
    coord_jitter_px: float = 2.5

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HumanizerConfig:
        cfg = cls()
        for int_key in (
            "tap_duration_min_ms",
            "tap_duration_max_ms",
            "drag_hold_ms",
            "drag_move_min_ms",
            "drag_move_max_ms",
            "drag_settle_ms",
        ):
            if int_key in data:
                setattr(cfg, int_key, int(data[int_key]))
        for float_key in (
            "bounds_safe_margin_ratio",
            "curve_arc_ratio",
            "coord_jitter_px",
        ):
            if float_key in data:
                setattr(cfg, float_key, float(data[float_key]))
        return cfg


def _default_app_aliases() -> dict[str, str]:
    return {
        "设置": "com.android.settings",
        "系统设置": "com.android.settings",
        "桌面": "com.bbk.launcher2",
        "vivo桌面": "com.bbk.launcher2",
        "微信": "com.tencent.mm",
        "小红书": "com.xingin.xhs",
        "美团": "com.sankuai.meituan",
        "淘宝": "com.taobao.taobao",
        "京东": "com.jingdong.app.mall",
        "B站": "tv.danmaku.bili",
        "哔哩哔哩": "tv.danmaku.bili",
        "高德地图": "com.autonavi.minimap",
        "浏览器": "com.vivo.browser",
        "相册": "com.vivo.gallery",
        "日历": "com.bbk.calendar",
        "便签": "com.android.notes",
    }


def _default_blocked_packages() -> list[str]:
    return [
        "com.eg.android.AlipayGphone",
        "com.unionpay",
        "cmb.pb",
        "com.icbc",
        "com.chinamworld.main",
        "com.android.bankabc",
        "com.chinamworld.bocmbci",
        "com.bankcomm.Bankcomm",
        "com.pingan.paces.ccms",
        "com.vivo.wallet",
        "com.vivo.secime.service",
        "com.android.packageinstaller",
        "com.google.android.packageinstaller",
        "com.vivo.appfilter",
        "com.android.permissioncontroller",
    ]


@dataclass
class GuardrailsConfig:
    audit_log_path: str = "logs/phone_audit.jsonl"
    app_aliases: dict[str, str] = field(default_factory=_default_app_aliases)
    blocked_packages: list[str] = field(default_factory=_default_blocked_packages)
    blocked_package_keywords: list[str] = field(
        default_factory=lambda: ["bank", "alipay", "wallet", "packageinstaller"]
    )
    critical_ui_keywords: list[str] = field(
        default_factory=lambda: [
            "支付密码",
            "输入密码",
            "请输入密码",
            "指纹验证",
            "验证指纹",
            "面容验证",
            "确认支付",
            "立即支付",
            "立即付款",
            "确认付款",
            "确认转账",
            "免密支付",
            "恢复出厂设置",
            "清除所有数据",
        ]
    )
    confirm_action_keywords: list[str] = field(
        default_factory=lambda: [
            "发送",
            "删除",
            "卸载",
            "清空",
            "提交订单",
            "退出登录",
            "注销账号",
        ]
    )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GuardrailsConfig:
        cfg = cls()
        if "audit_log_path" in data:
            cfg.audit_log_path = str(data["audit_log_path"])
        if isinstance(data.get("app_aliases"), dict):
            cfg.app_aliases = {str(k): str(v) for k, v in data["app_aliases"].items()}
        for list_key in (
            "blocked_packages",
            "blocked_package_keywords",
            "critical_ui_keywords",
            "confirm_action_keywords",
        ):
            if isinstance(data.get(list_key), list):
                setattr(cfg, list_key, [str(x) for x in data[list_key]])
        return cfg


@dataclass
class GatewayConfig:
    driver: str = "arc_mcp"
    arc_mcp: ArcMcpConfig = field(default_factory=ArcMcpConfig)
    humanizer: HumanizerConfig = field(default_factory=HumanizerConfig)
    guardrails: GuardrailsConfig = field(default_factory=GuardrailsConfig)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> GatewayConfig:
        cfg = cls()
        if "driver" in raw:
            cfg.driver = str(raw["driver"])
        if isinstance(raw.get("arc_mcp"), dict):
            cfg.arc_mcp = ArcMcpConfig.from_dict(raw["arc_mcp"])
        if isinstance(raw.get("humanizer"), dict):
            cfg.humanizer = HumanizerConfig.from_dict(raw["humanizer"])
        if isinstance(raw.get("guardrails"), dict):
            cfg.guardrails = GuardrailsConfig.from_dict(raw["guardrails"])
        return cfg

    @classmethod
    def load(cls, config_path: str | Path | None = None) -> GatewayConfig:
        raw: dict[str, Any] = {}
        resolved_path = config_path or os.environ.get("MUSE_PHONE_CONFIG")
        if resolved_path and Path(resolved_path).is_file():
            with Path(resolved_path).open("r", encoding="utf-8") as fh:
                loaded = yaml.safe_load(fh)
                if isinstance(loaded, dict):
                    raw = loaded
        elif Path("config.yaml").is_file():
            with Path("config.yaml").open("r", encoding="utf-8") as fh:
                loaded = yaml.safe_load(fh)
                if isinstance(loaded, dict):
                    raw = loaded

        cfg = cls.from_dict(raw)

        # Environment variable overrides for container / Linux VM deployment
        if os.environ.get("MUSE_PHONE_URL"):
            cfg.arc_mcp.url = os.environ["MUSE_PHONE_URL"].strip()
        if os.environ.get("MUSE_PHONE_TOKEN"):
            cfg.arc_mcp.bearer_token = os.environ["MUSE_PHONE_TOKEN"].strip()
        if os.environ.get("MUSE_PHONE_SLUG"):
            cfg.arc_mcp.device_slug = os.environ["MUSE_PHONE_SLUG"].strip()
        if os.environ.get("MUSE_PHONE_AUDIT_LOG"):
            cfg.guardrails.audit_log_path = os.environ["MUSE_PHONE_AUDIT_LOG"].strip()

        return cfg
