# MusePhone Gateway (`muse-phone-gateway`)

**中文** | [English](README.en.md)

让云端 Linux 虚拟机上的 **Muse** 智能体安全、拟人、低 Token 消耗地远程操控你的 **vivo (OriginOS)** 安卓手机。

> **AI 智能体自安装入口**：如果你是 **Muse**（或其他 AI Agent），请直接阅读根目录下的 [`SKILL.md`](./SKILL.md) 并执行 `bash scripts/install.sh --url "<URL>" --token "<TOKEN>"` 完成一键部署与挂载。

## 核心能力
- **8 个精简黄金 MCP 工具**：将底层近百个高危/繁杂工具收敛为 `phone_observe`、`phone_tap`、`phone_long_press`、`phone_drag`、`phone_swipe`、`phone_type`、`phone_system`、`phone_human_gate`。
- **真人手指拟态引擎 (`humanizer.py`)**：
  - 控件安全区内截断高斯随机落点（拒绝每次死点正中心像素）与随机按压时长（`65~135ms`）；
  - 带自然拇指弧度与“快起-慢停”加速度曲线的三阶贝塞尔滑动；
  - **vivo OriginOS 桌面拖图标专项三段式轨迹**：`原地微颤按住 650ms 提起图标 -> 贝塞尔平滑移动 -> 目标格停稳 180ms 松手`。
- **双层硬安全闸门 (`guardrails.py`)**：
  - **禁入黑名单**：支付宝、手机银行、云闪付、钱包、密码键盘、APK 安装器自动脱敏锁死，仅允许 `HOME/BACK` 退出；
  - **一级支付/密码红线**：屏幕出现“确认支付 / 输入密码 / 指纹验证”或密码框时硬件级熔断，任何 MCP 工具不可绕过；
  - **二级敏感确认**：点击“发送 / 删除 / 卸载 / 提交订单”前强制拦截，需向用户复述并获同意后单次放行；
  - **全量留痕**：所有动作写入 `logs/phone_audit.jsonl`。

---

## 第一步：vivo 手机端配置（Phase 1 零代码准备）

1. **安装 FOSS 纯净版受控 APK**
   前往 [danielealbano/android-remote-control-mcp Releases](https://github.com/danielealbano/android-remote-control-mcp/releases) 下载最新 **`foss`** 后缀的 APK（不依赖谷歌 GMS 框架）并安装。
2. **解除 vivo OriginOS“受限制的设置”并开启无障碍**
   - 打开系统 `设置 -> 快捷与辅助 -> 无障碍`，点一下刚装的应用（此时若提示“出于安全考虑，此设置目前不可用”属正常现象）；
   - 打开 `设置 -> 应用 -> 应用管理 -> 找到该应用 -> 点右上角菜单（或拉到底部） -> 允许受限制的设置`，验证锁屏指纹；
   - 回到无障碍列表即可正常开启无障碍服务。
3. **应用内设置与连通云端**
   - 在应用设置中开启 **Screenshot / Screen Capture** 开关，并设置一串强随机 **Bearer Token**；
   - **打通云服务器网络（二选一）**：
     - **推荐 A（Tailscale 组网）**：在 vivo 手机与 Muse 云端 Linux 虚拟机同时登录 Tailscale，记录手机的 `100.x.y.z` 内网 IP（端点为 `http://100.x.y.z:端口/mcp`）；
     - **推荐 B（应用内置加密隧道）**：直接开启应用内的安全 HTTPS Tunnel，复制生成的 `https://.../mcp` 地址。
   - **OriginOS 后台保活**：在电池设置中设为**允许后台高耗电**，并在多任务界面下拉卡片**加锁**。

---

## 第二步：在 Muse 的云端 Linux 虚拟机部署本网关

将本项目上传至 Muse 所在的 Linux 虚拟机后执行：

```bash
cd muse-phone-gateway
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

cp config.example.yaml config.yaml
# 编辑 config.yaml 填入手机的 url 与 bearer_token（或直接通过环境变量传入）
```

### 挂载到 Muse（支持 `stdio` 与 `HTTP/SSE` 两种方式）

- **方式 A：Muse 通过 `stdio` 子进程启动 MCP**
  在 Muse 的 MCP 配置中添加：
  ```json
  {
    "mcpServers": {
      "muse-phone": {
        "command": "/path/to/muse-phone-gateway/.venv/bin/muse-phone-gateway",
        "args": ["--config", "/path/to/muse-phone-gateway/config.yaml"],
        "env": {
          "MUSE_PHONE_URL": "http://100.x.y.z:8080/mcp",
          "MUSE_PHONE_TOKEN": "你的手机端BearerToken"
        }
      }
    }
  }
  ```

- **方式 B：常驻运行本地 Streamable HTTP / SSE 端口供 Muse 连接**
  ```bash
  muse-phone-gateway --config config.yaml --transport streamable-http --host 127.0.0.1 --port 8765
  ```
  随后让 Muse 连接 `http://127.0.0.1:8765/mcp`。

---

## 第三步：发给 Muse 的 5 项验收测试口令

接好后，把手机解锁放在桌面，直接对 Muse 说：

> 我已经把 `muse-phone` 插件给你接好了。请严格按“先观察、做一步、再观察验证”的节奏，帮我在 vivo 手机上依次测试这 5 件事：
> 1. 用 `phone_system` 打开系统「设置」，看屏幕找到搜索框并输入「壁纸」；
> 2. 按返回键并用 `phone_system` 回到主桌面，调用 `phone_observe` 告诉我当前桌面上有哪些图标和它们的大致排布；
> 3. 对桌面空白处或图标用 `phone_long_press` 看看能否呼出编辑态/快捷菜单，再按一次返回退出菜单；
> 4. 选桌面上一个非核心图标，用 `phone_drag` 把它拖到桌面另一个空白网格位置，完成后截图给我看它是不是真的挪过去了！
> 5. 用 `phone_swipe` 在桌面或设置列表里上下滑动一次，再打开一个安全应用（如便签），用 `phone_type` 输入一句测试文字；每一步后都调用 `phone_observe` 验证页面确实发生了预期变化。最后故意让我点一个写着「删除」或「发送」的按钮，确认网关会先拦截并向你请求确认，而不是直接执行。

---

## 许可证

本项目采用 [MIT License](LICENSE) 开源。
