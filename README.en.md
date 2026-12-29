# MusePhone Gateway (`muse-phone-gateway`)

[中文](README.md) | **English**

Let a **Muse** agent running in a cloud Linux VM control your **vivo (OriginOS)** Android phone remotely — safely, with human-like gestures, and with low token usage.

> **Agent self-install entry point**: if you are **Muse** (or another AI agent), read [`SKILL.md`](./SKILL.md) in the repo root and run `bash scripts/install.sh --url "<URL>" --token "<TOKEN>"` for one-command deployment and mounting.

## Core capabilities

- **8 focused MCP tools**: the ~100 raw, high-risk tools of the underlying phone-side app are distilled into `phone_observe`, `phone_tap`, `phone_long_press`, `phone_drag`, `phone_swipe`, `phone_type`, `phone_system`, and `phone_human_gate`.
- **Human-finger gesture engine (`humanizer.py`)**:
  - Truncated-Gaussian random tap points inside each control's safe zone (never dead-center every time) and randomized press durations (`65–135 ms`);
  - Cubic-Bézier swipes with a natural thumb arc and a "fast start, slow stop" acceleration curve;
  - **A dedicated 3-stage trajectory for dragging OriginOS home-screen icons**: `hold with micro-tremor for 650 ms to lift the icon -> smooth Bézier move -> settle for 180 ms before releasing`.
- **Two-layer hard safety guardrails (`guardrails.py`)**:
  - **Blocked-package list**: Alipay, mobile banking apps, UnionPay, wallets, password keyboards, and APK installers are locked down — only `HOME`/`BACK` exits are allowed;
  - **Tier-1 payment/password red line**: if the screen shows a payment confirmation, password field, or fingerprint prompt, everything circuit-breaks. No MCP tool can bypass it;
  - **Tier-2 sensitive-action confirmation**: taps on "Send / Delete / Uninstall / Submit order" are intercepted and require the user to confirm the exact action before a single execution is allowed;
  - **Full audit trail**: every action is written to `logs/phone_audit.jsonl`.

---

## Step 1: Phone-side setup (vivo, zero code)

1. **Install the FOSS build of the controlled app**
   Download the latest APK with the **`foss`** suffix (no Google GMS dependency) from [danielealbano/android-remote-control-mcp Releases](https://github.com/danielealbano/android-remote-control-mcp/releases) and install it.
2. **Lift OriginOS "restricted settings" and enable accessibility**
   - Open `Settings -> Shortcuts & accessibility -> Accessibility` and tap the newly installed app (a "for your security, this setting is currently unavailable" notice at this point is normal);
   - Open `Settings -> Apps -> App management -> the app -> top-right menu (or scroll to the bottom) -> Allow restricted settings`, and verify with your lock-screen fingerprint;
   - Return to the accessibility list and enable the accessibility service.
3. **In-app settings and cloud connectivity**
   - Enable the **Screenshot / Screen Capture** toggle in the app settings, and set a strong random **Bearer Token**;
   - **Connect the cloud VM to the phone (pick one)**:
     - **Option A (recommended, Tailscale)**: sign in to Tailscale on both the vivo phone and Muse's cloud Linux VM, and note the phone's `100.x.y.z` address (endpoint: `http://100.x.y.z:<port>/mcp`);
     - **Option B (built-in encrypted tunnel)**: enable the app's built-in secure HTTPS tunnel and copy the generated `https://.../mcp` URL.
   - **OriginOS background keep-alive**: set the app to **allow high background power usage** in battery settings, and **lock** its card in the recents screen.

---

## Step 2: Deploy this gateway on Muse's cloud Linux VM

Upload this project to the Linux VM where Muse runs, then:

```bash
cd muse-phone-gateway
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

cp config.example.yaml config.yaml
# Edit config.yaml with the phone URL and bearer_token (or pass them via environment variables)
```

### Mounting into Muse (stdio or HTTP/SSE)

- **Option A: Muse launches the MCP server as a `stdio` subprocess**
  Add this to Muse's MCP configuration:
  ```json
  {
    "mcpServers": {
      "muse-phone": {
        "command": "/path/to/muse-phone-gateway/.venv/bin/muse-phone-gateway",
        "args": ["--config", "/path/to/muse-phone-gateway/config.yaml"],
        "env": {
          "MUSE_PHONE_URL": "http://100.x.y.z:8080/mcp",
          "MUSE_PHONE_TOKEN": "your-phone-side-bearer-token"
        }
      }
    }
  }
  ```

- **Option B: Run a local Streamable HTTP / SSE endpoint for Muse to connect to**
  ```bash
  muse-phone-gateway --config config.yaml --transport streamable-http --host 127.0.0.1 --port 8765
  ```
  Then point Muse at `http://127.0.0.1:8765/mcp`.

---

## Step 3: The 5 acceptance tests to give Muse

Once connected, unlock the phone, leave it on the home screen, and say to Muse:

> I've connected the `muse-phone` plugin for you. Please strictly follow an "observe first, take one step, then observe again to verify" rhythm, and test these 5 things on my vivo phone in order:
> 1. Use `phone_system` to open the system Settings, find the search box, and type "wallpaper";
> 2. Press Back and use `phone_system` to return to the home screen, then call `phone_observe` and tell me which icons are on the home screen and roughly how they are arranged;
> 3. Use `phone_long_press` on a blank area or an icon to see if the edit mode / shortcut menu appears, then press Back once to exit the menu;
> 4. Pick a non-essential home-screen icon and use `phone_drag` to move it to another empty grid position; when done, show me a screenshot so I can see whether it really moved!
> 5. Use `phone_swipe` to scroll up and down once on the home screen or in a settings list, then open a safe app (e.g. Notes) and use `phone_type` to enter a line of test text; after each step, call `phone_observe` to verify the screen actually changed as expected. Finally, deliberately try to tap a button labeled "Delete" or "Send" and confirm the gateway intercepts it and asks me for confirmation instead of executing it directly.

---

## License

This project is open-sourced under the [MIT License](LICENSE).
