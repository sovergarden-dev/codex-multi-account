# Codex Multi-Account (`codex-multi-account`)

Unified Hermes Agent + Desktop plugin to connect, monitor, rotate, redeem banked resets, and pin multiple ChatGPT / OpenAI Codex OAuth subscriptions (`Plus`, `Pro`, `Team`, `Enterprise`) directly inside Hermes's native `credential_pool["openai-codex"]` with zero external proxy processes and zero duplicated OAuth secrets.

## Features

1. **Multi-Account OAuth Sign-In (`Settings > Plugins > Codex Multi-Account` & `hermes codex-pool login`)**
   - Connect additional ChatGPT accounts via **Device Code** (paste into an Incognito window), **Browser PKCE (`localhost:1455` with automatic fallback to Device Code)**, or **JSON File / Paste JSON** (single or bulk import supporting Codex CLI `tokens`, flat snake/camelCase, 9Router `providerConnections`/`data`, and `accounts` payloads).
   - Appends independent `PooledCredential` entries into `credential_pool["openai-codex"]` without overwriting your primary connected account.
   - Humanizes generic `device_code` labels automatically using the decoded JWT email prefix (`alice` -> `codex-alice`) and blocks accidental duplicate principals.
2. **Quota-Aware Failover, 5h/7d Bars & Banked Reset Redemption**
   - Reads per-account usage windows via Hermes's `agent.account_usage` (`read_only=True` with identity caching) and auto-refreshes stale windows in the background when opening the settings page.
   - Detects `100%` weekly or session exhaustion (`Quota 0%`), syncs proactive `reset_at` cooldowns into `CredentialPool` so all four strategies (`fill_first`, `least_used`, `round_robin`, `random`) skip `0%` accounts without wasting a `429` round-trip, promotes a healthy `<100%` account to `#1`, and pauses exhausted virtual seats until reset.
   - 1-click **Use for Main Chat** routing banner (switches `config.yaml`'s `model` directly to `openai-codex` or a pinned `codex-<seat>`), **Redeem Reset (`N` banked)** per account, **Use Next (`#1`)**, **`↑` / `↓` slot reordering**, **Park / Unpark**, **Reset Cooldown**, **Rename**, **Remove**, **Strategy Switcher**, **Balance Least-Used**, and **Vietnamese / English UI switcher**.
   - Live remaining quota badges inside Hermes's Chat Model Picker (`MODEL_MENU_ROW_AREA`), bottom-right status-bar indicator (`Codex <ready>/<total> · <tightest_left>%` with `<=10%` amber early warning), exact local reset wall-clock tooltips, and Command Palette (`Ctrl+K`) actions.
3. **Toggleable Per-Account Virtual Model Providers (`expose_account_providers`)**
   - Exposes each healthy, non-exhausted account as its own selectable provider (`codex-<seat>`) across **Models**, **True-MoA** (Proposer / Aggregator), and **Subagent Delegation** while single-use refresh tokens stay lock-serialized in `credential_pool["openai-codex"]`.

## Installation & Sync

1. Sync this repository into your local Hermes installation:
   ```powershell
   python scripts/sync_live.py
   ```
2. In **Hermes Desktop**, open **Settings -> Plugins -> Manage plugins ->**, locate **`codex-multi-account`**, and ensure both **`Agent`** and **`Desktop`** switches are turned **ON**.

## Usage

- **Desktop UI:** Open **Settings -> Plugins -> Codex Multi-Account** (or click the `Codex` chip on the bottom-right status bar).
- **CLI:**
  ```powershell
  hermes codex-pool status --refresh
  hermes codex-pool login
  hermes codex-pool login --browser --label work-pro
  hermes codex-pool import-json <path.json> [--label <name>]
  hermes codex-pool balance
  hermes codex-pool redeem-reset 1
  ```
- **Chat Slash Command:**
  - `/codex-pool status [--refresh]`
  - `/codex-pool login [--browser] [--label <name>]`
  - `/codex-pool import-json <path.json> [--label <name>]`
  - `/codex-pool balance`
  - `/codex-pool use <id|label|#>`
  - `/codex-pool move <id|label|#> <slot_number>`
  - `/codex-pool activate [openai-codex|codex-<seat>] [model]`
  - `/codex-pool park <id|label|#>` / `/codex-pool unpark <id|label|#>`
  - `/codex-pool reset [id|label|#]`
  - `/codex-pool redeem-reset <id|label|#> [--force]`
  - `/codex-pool rename <id|label|#> <new-label>`
  - `/codex-pool strategy <fill_first|least_used|round_robin|random>`
  - `/codex-pool providers <on|off>`

## Verification

Run the offline sandboxed test suite (touches zero live user files or network endpoints):
```powershell
python tests/test_codex_multi_account.py
```
