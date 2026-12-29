---
name: muse-phone
description: Install, configure, and operate the MusePhone humanized gesture & security MCP gateway to remotely control the user's Android (vivo OriginOS) phone. Read this file first when installing from GitHub or operating the phone.
---

# MusePhone Skill (For Muse AI Agent)

本仓库是一个运行在你的 **Linux 虚拟机** 上的安全与拟人手势 MCP 网关（`muse-phone-gateway`）。它将底层手机端无障碍接口裁剪、加固并拟人化为 **8 个核心工具**，让你能像操控电脑一样看手机屏幕、点击、输入中文、长按及拖动桌面图标。

---

## 一、 AI 自安装与接入指南（Linux 虚拟机执行）

当用户把本仓库地址连同手机端连接地址（`<PHONE_URL>`）与密钥（`<BEARER_TOKEN>`）发给你时，请直接在你的 Linux 环境中按以下步骤完成自部署：

### 1. 一键安装与配置
```bash
git clone <REPO_URL> muse-phone-gateway
cd muse-phone-gateway

# 自动创建虚拟环境、安装依赖、写入权限 600 的 config.yaml、运行自检测试并探测手机连通性
bash scripts/install.sh --url "<PHONE_URL>" --token "<BEARER_TOKEN>"
```
> **安全红线**：`config.yaml` 中含有控制用户手机的密钥，已被 `.gitignore` 忽略，**严禁**将其提交、打印到公开渠道或推送到远端仓库。

### 2. 挂载进你的 MCP 客户端（二选一）
- **如果你支持 `stdio` 子进程方式挂载 MCP**：
  使用 `install.sh` 输出的 `command` 与 `args`（即 `<REPO_DIR>/.venv/bin/python -m muse_phone.server --config <REPO_DIR>/config.yaml --transport stdio`）。
- **如果你倾向通过本地 HTTP 端口接入 MCP**：
  加上 `--daemon` 参数启动常驻后台服务：
  ```bash
  bash scripts/install.sh --url "<PHONE_URL>" --token "<BEARER_TOKEN>" --daemon --port 8765
  ```
  健康检查地址为 `http://127.0.0.1:8765/health`，MCP 接入地址为 **`http://127.0.0.1:8765/mcp`**。

---

## 二、 8 个手机操控工具速查表

| 工具名 | 适用场景 | 关键参数说明 |
| :--- | :--- | :--- |
| `phone_observe` | 看当前屏幕（每轮动作前后必调） | `include_screenshot=True` 返回带标注框截图 + 精简控件表（含 `node_id` 与 `0~1000` 归一化中心坐标）。 |
| `phone_tap` | 点击按钮 / 图标 / 输入框 | **优先传 `node_id`**（网关自动在安全区内做高斯随机落点）；无节点画布才传 `0~1000` 的 `x, y`。 |
| `phone_long_press` | 长按图标或空白处呼出菜单 | 传 `node_id` 或 `x, y`，默认 `duration_ms=720`（自带手指微颤）。 |
| `phone_drag` | **桌面美化 / 挪图标 / 建文件夹** | 传 `from_node_id`（或 `from_x, from_y`）与 `to_x, to_y`（或 `to_node_id`）。底层已封装 `原地按住 650ms -> 贝塞尔弧线移动 -> 停稳 180ms 松手`，**切勿用 `phone_swipe` 拖桌面图标**。 |
| `phone_swipe` | 上下滚动列表、左右切换桌面分屏 | 传 `direction`（`"up"` 向上滑看下方内容 / `"down"` / `"left"` 去右一屏 / `"right"` 去左一屏）或起止归一化坐标。 |
| `phone_type` | 输入中文或英文文本 | 传 `text`，可选 `node_id`（不传则自动写入当前聚焦输入框）和 `clear_first=True`。 |
| `phone_system` | 系统按键与直接开 App | `action` 支持 `"HOME"`、`"BACK"`、`"RECENTS"`、`"DISMISS_KEYBOARD"`、`"NOTIFICATIONS"`、`"OPEN_APP"`（配合 `app_name="设置"` / `"微信"` 等）。 |
| `phone_human_gate` | 求助机主或解锁二级敏感操作 | 遇到锁屏/密码/支付时调 `mode="request_help"`；遇到“发送/删除/卸载”被拦截时，先在聊天询问用户获同意，再调 `mode="confirm_action"` 传入指纹码单步解锁。 |

---

## 三、 操控 vivo (OriginOS) 手机的行为铁律

1. **严格单步闭环**：永远遵守 **`phone_observe` → 执行 1 步动作 → `phone_observe` 验证结果**。绝不允许在未重新观察屏幕的情况下连续盲发多步点击，因为 `node_id` 会随界面滚动和弹窗发生变化，且中间可能出现弹窗打断。
2. **坐标制式统一**：所有坐标参数（`x`, `y`, `from_x`, `to_x` 等）均为 **`0 ~ 1000` 归一化相对坐标**（左上角 `(0, 0)`，中心 `(500, 500)`，右下角 `(1000, 1000)`），网关会自动换算为 vivo 手机的真实物理像素，请勿自行传入 `1080` 或 `2800` 等物理像素值。
3. **绝对服从安全闸门**：
   - 当返回 `[安全拦截:BLOCKED_PACKAGE]`（如误入支付宝/银行/安装器）时，只允许调用 `phone_system(action="HOME")` 或 `"BACK"` 退出；
   - 当返回 `[安全拦截:CRITICAL_UI]`（支付确认、密码框、指纹验证）时，必须调用 `phone_human_gate(mode="request_help", reason="...")` 请用户本人在手机上完成，严禁尝试绕过；
   - 当返回 `[安全拦截:CONFIRM_REQUIRED]`（如点击“发送”、“删除”、“卸载”）时，**严禁未经询问擅自调用 `confirm_action`**！必须在聊天里向用户复述具体要发送/删除的内容，等用户回复确认后，才能携带 `target_fingerprint` 和用户的回复摘要解锁单次执行。
