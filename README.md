# Codex Multi-Account (`codex-multi-account`)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Hermes Plugin Catalog](https://img.shields.io/badge/Hermes%20Catalog-codex--multi--account--monitor-blueviolet.svg)](https://github.com/NousResearch/hermes-agent/blob/main/plugin-catalog/codex-multi-account-monitor.yaml)
[![CI](https://github.com/sovergarden-dev/codex-multi-account/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/sovergarden-dev/codex-multi-account/actions/workflows/ci.yml)

![Codex Multi-Account banner](assets/banner.webp)

Unified Hermes Agent + Desktop plugin to connect, monitor, rotate, redeem banked resets, and pin multiple ChatGPT / OpenAI Codex OAuth subscriptions (`Plus`, `Pro`, `Team`, `Enterprise`) directly inside Hermes's native `credential_pool["openai-codex"]` with zero external proxy processes and zero duplicated OAuth secrets.

### Choose Your Edition

| Edition | Best for | Install |
| --- | --- | --- |
| **Codex Multi-Account Monitor** *(read-only, official Hermes Marketplace)* | Side-by-side 5h/weekly quota bars, local reset times, low-quota alerts, 9 UI languages ([details](market/codex-multi-account-monitor/README.md)) | `hermes plugins install codex-multi-account-monitor` *(or Hermes Desktop Marketplace)* |
| **Codex Multi-Account** *(full plugin, repo root)* | Multi-account OAuth login/import, quota-aware failover, per-account `codex-<seat>` virtual providers, Auto-ping & banked reset redemption | See [Installation & Sync](#installation--sync) below |

![Codex Multi-Account Monitor preview](market/codex-multi-account-monitor/assets/accounts.png)

## Features

1. **Multi-Account OAuth Sign-In (`Settings > Plugins > Codex Multi-Account` & `hermes codex-pool login`)**
   - Connect additional ChatGPT accounts via **Device Code** (paste into an Incognito window), **Browser PKCE (`localhost:1455`)**, or **JSON File / Paste JSON** (single or bulk import supporting Codex CLI `tokens`, flat snake/camelCase, 9Router `providerConnections`/`data`, and `accounts` payloads).
   - In Desktop, **Start Sign-In** creates a link. Choose **Open Authorization Link** or copy it to another browser. The local callback finishes automatically. On another computer, copy the entire `http://localhost:1455/auth/callback?…` address after approval, even if the browser cannot connect to localhost. Paste it into the original dialog and select **Confirm** within five minutes. Treat the URL as private. If the callback port is busy or access is denied, Desktop offers **Retry** or **Use Device Code**.
   - Sign-in belongs to the Hermes profile that started it. Cancelling a pending sign-in prevents it from saving. If the save already completed, Desktop reports the result.
   - Select a new file to replace the previous import. A read or syntax error clears the selection. Both token fields must be non-empty strings. Successful accounts in a batch share one provider sync and one update notification.
   - Appends independent `PooledCredential` entries into `credential_pool["openai-codex"]` without overwriting your primary connected account.
   - Humanizes generic `device_code` labels automatically using the decoded JWT email prefix (`alice` -> `codex-alice`) and blocks accidental duplicate principals.
2. **Quota-Aware Failover, 5h/7d Bars & Banked Reset Redemption**
   - Checks usage through the Hermes account-usage API in read-only mode. Session open, Codex API requests during long runs, completed turns and Desktop trigger background checks when cached data expires, approaches an enabled reserve floor, or a window resets. When a session-open, full-pool, or HTTP 429 check overlaps with active Codex API requests, shared `openai-codex` traffic merges into the full-pool pass while seat-scoped `codex-<seat>` refreshes remain queued for their own pass, and failed checks or plugin reloads re-queue pending work per Hermes profile instead of dropping it. Failed checks keep the last valid values marked as uncertain. Desktop checks the next deadline again when its window becomes visible. Closing Desktop stops its polling. The Gateway continues to handle session hooks and scheduled Auto-pings while it runs.
   - If a quota check returns HTTP 401, the plugin asks Hermes to renew the affected local Codex sign-in once and retries with the replacement credential. A persistent 401 pauses the account's pool eligibility until you sign in again or a valid quota check succeeds for the same account, while automatic quota rechecks back off for 30 minutes. **Check Quota** can recheck earlier. Reconnect the primary account in **Settings → Providers → Accounts** and additional accounts with **Re-auth**.
   - In shared `openai-codex` chats, Fill First applies to new chats and the next Messaging Gateway turn. An already-open Desktop or TUI chat tab may keep using its current account until the agent rebuilds or Hermes rotates credentials. If slots 1 and 2 run out and recover in reverse order, selection follows 1 → 2 → 3 → 2 → 1. Pinned seats stay bound to their own account. External routers choose their own credentials. Round Robin follows Hermes’s native order.
   - 1-click **Use for Main Chat** routing banner (switches `config.yaml`'s `model` directly to `openai-codex` or a pinned `codex-<seat>`), **Redeem Reset (`N` banked)** per account, **Use Next (`#1`)**, **`↑` / `↓` slot reordering**, **Account switch**, **Reset Cooldown**, **Rename**, **Remove**, **Strategy Switcher**, **Balance Least-Used**, and **Vietnamese / English UI switcher**.
   - Model-aware quota badges, a status chip showing expected priority, separate model cooldowns, a 50-event history and Desktop/Gateway diagnostics. The arrow identifies the next eligible slot for the indicated model. Actual request attribution belongs to Hermes.
   - **Configurable 5h and 7d Quota Reserve Floors**: Independent toggle and remaining-% inputs (`reserve_5h_enabled` / `reserve_5h_pct` and `reserve_7d_enabled` / `reserve_7d_pct`, integers `1`-`99`, off and `10%` by default) in **Settings → Plugins → Codex Multi-Account** skip an account as soon as remaining 5h or 7d allowance reaches or falls below the target (`quota_reserved`, displayed as `RESERVED` in CLI/chat) without burning banked reset credits. Usage checks run on `quota_refresh_minutes` (automatically tightening to 1 minute within 15 percentage points of an active reserve target when idle, or to 1 minute during active Codex API requests and 30 seconds near the target, scoped to that seat on `codex-<seat>` requests and falling back to the full pool if a seat slug is unmatched or retired), session open, Codex API requests, and completed turns; an already-running single turn with multiple tool calls retains its active account until the turn finishes or hits HTTP 429, while new turns, chats, and subagents skip reserved accounts. If every pooled account is paused or reserved, Hermes can fall back to the single primary login outside the pool.
3. **Toggleable Per-Account Virtual Model Providers (`expose_account_providers`)**
   - Exposes each healthy, non-exhausted account as its own selectable provider (`codex-<seat>`) across **Models**, **True-MoA** (Proposer / Aggregator), and **Subagent Delegation** while single-use refresh tokens stay lock-serialized in `credential_pool["openai-codex"]`, isolating virtual-seat visibility and background quota workers per Hermes profile home (`HERMES_HOME`) so loading, disabling, or unloading one profile never hides or drops another profile's matching `codex-<seat>` provider or refresh queue.

## Installation & Sync

Requires Hermes Agent **1.0.1 or later** for credential updates that preserve the owner's order.

1. Close Desktop and stop the Gateway before updating. From the repository root, run
   ```powershell
   python scripts/sync_live.py
   ```
2. The installer stages and checks the runtime files before replacing them. It restores previous files if a replacement fails. For a locked file, close the process holding the file and rerun the command. If restoration also fails, the error lists the files and the recovery directory. After a forced shutdown, rerun the installer before starting Hermes. An existing Desktop marker (`.hermes-package.json`) must contain valid JSON with `"package": "codex-multi-account"`. If validation fails, check the target folder and recover the correct marker before retrying.
3. Start the Gateway and reopen Desktop. Under **Settings → Plugins → Manage plugins**, enable both **Agent** and **Desktop** for `codex-multi-account`. Use matching Desktop and Gateway files. Protocol 10 checks the order you saw before moving a row, the warnings you confirmed before turning an account off, the Auto-ping settings you started editing, the active 5h/7d quota reserve settings, and the expected cooldown state before clearing a runtime cooldown. If the versions differ, update both components and restart them before using these controls.

## Account switches and Auto-ping

Turn an account off to pause new selections, pinned access, quota checks and Auto-ping. The account keeps its sign-in, slot, provider ID, cooldowns and schedule. Turning it back on refreshes stale quota. A pinned seat or the last eligible account asks for confirmation before turning off. The Gateway checks those warnings again before saving. If another window changes them, review the new list and confirm again. The status chip counts eligible accounts out of enabled accounts. Its tooltip shows how many are saved. The overview counts eligible accounts whose quota still needs verification. Open **Details** on an account card for technical metadata (`id`, turns served, exact timestamps, and stale quota on paused or 401 accounts), Auto-ping logs, model limit clearing, **Rename**, and **Remove**. On cards in a runtime cooldown, **Reset Cooldown** sits on the primary action row instead of inside **Details**, showing the cooldown provenance in its confirmation dialog and lifting only the account-level Hermes runtime pause without spending a banked Reset credit or clearing model limits. If the selected account disappears, Desktop refreshes the list and cancels the action.

If switching an account reports a write error, refresh the account list and check the switch and remaining cooldown. Once storage is writable, retry the intended action. The plugin saves an active runtime deadline before parking and reconciles both stores on retry. A slot can remain unavailable until that deadline passes.

If Desktop or the CLI reports an unreadable `state.json`, keep the original file in the active profile's plugin data directory. Check read access and retry. For damaged JSON or a malformed schedule or Reset receipt, stop the Gateway and restore the latest valid copy for that profile. Preserve any outstanding Reset receipt. If its outcome is uncertain, verify quota and remaining credits before resuming redemption. The plugin suspends state-dependent work while the file is unreadable.

**Auto-ping starts off. Each attempt is a real model request and may consume quota.** Select the lightning button on an account (showing **On**, **Paused**, or **Off**, with the current waiting reason, model, and next check time in its tooltip, screen-reader description, and **Details**), choose a mode, review the model, then select **Save**. When a cooldown is active, the dialog shows a cooldown notice with its end time and **Reset Cooldown** guidance without loading models while still letting you switch Auto-ping to **Off**. New configurations default to **Auto**. If the new suggestion differs from the saved model, the picker shows both. Closing the dialog keeps the saved model. It prefers `gpt-6-luna`, then `gpt-5.6-terra`, then `gpt-5.6-luna`, then the first available model in that account’s verified catalog. You can also choose a specific model. The Gateway keeps the saved model until you change the configuration. Saving the same settings preserves pending quota checks and the next scheduled time. If someone edits the settings in another window, select **Reload settings** to compare the saved settings with your draft. Pausing all accounts keeps your draft valid. Model verification surfaces distinct messages for authorization, rate-limit, connection, or empty-catalog errors and offers **Retry** only for retryable failures, while a temporary preview failure also offers **Retry** with the same inputs. If the suggested model changes while saving, refresh the list and review the new selection. Choose a single scheduler per account if you also use 9Router.

- **After reset** checks for two fresh readings of an unused five-hour allowance, a moving reset deadline and available weekly quota. The first reading sets a baseline. An account with only a weekly window skips the ping.
- **Scheduled** accepts one to four daily times spaced five hours apart in an IANA time zone. For example, 09:30 with three slots in `Asia/Ho_Chi_Minh` gives 09:30, 14:30 and 19:30. Review the scheduled times, the earliest possible ping and the pool's nominal daily maximum before saving. The preview uses your model choice, including Auto, and updates at the next time boundary. The earliest time accounts for prior attempts and skipped slots. Changing the schedule clears a skipped preflight while preserving the five-hour minimum after an actual attempt. The Gateway starts checking one minute early and can skip a slot when it cannot confirm an idle window. The default dispatch window is the scheduled minute. Optional catch-up considers only the latest missed slot for up to 30 minutes. If the preceding window is still active, the Gateway checks again when it ends if two readings at least 30 seconds apart can still fit. Missing daylight-saving times are skipped and repeated times use the first occurrence. Windows Python requires IANA zone data such as `tzdata`.
- **Pause all auto-pings** appears when multiple accounts are configured or the pool is paused. Resuming skips missed slots and starts with a fresh observation. Setting an individual mode to **Off** cancels pending work. An already dispatched request can still finish.
- The owning profile's Gateway runs the checks independently of Desktop and chat sessions. Each account has a five-hour minimum between attempts across both modes and restarts. A check cancelled before dispatch leaves the attempt counter untouched. If dispatch starts and the reply is lost, the five-hour minimum still applies. A ping sends a fixed short prompt to the official Codex endpoint with storage disabled. It uses its own counter, omits chat history and tools, and never switches account, changes model or redeems a Reset credit on errors. An error preparing an account or checking its quota window delays that account while other eligible checks continue. A shared lock or storage failure stops the current pass.
- **Model replied** requires a completed stream. **New window confirmed** also requires fresh quota data with a five-hour deadline matching the attempt. When usage still reads 0%, two readings at least 30 seconds apart must show the same deadline. The follow-up only checks usage. A lost connection or interrupted Gateway can leave an attempt unconfirmed. Check the next check time, latest result, daily attempt count and skip reason inside **Details** on the card. A quota refresh reads usage without sending a model request.

## Priority and recovery

- After an upgrade, select **Fill First** and use the arrows to restore the order you want, including exhausted accounts. If another window reorders the list first, Desktop reloads it. A history warning after a verified move means the priority change took effect. Earlier releases could replace the saved first slot. **Balance** compares verified windows shared by accounts eligible for the model shown on the dashboard, weekly first and then five-hour usage. It preserves priority when the readings have no comparable window. If none qualifies, refresh quota and try again. Automatic promotion only applies to the other strategies.
- Choose **Use for Main Chat** with `openai-codex` to route new chats through the shared pool. A session can have its own provider. Use an individual seat to pin a separate model or agent. The arrows and **Use Next** affect the shared pool. A pinned session or an external router such as 9Router chooses its own account. To follow pool priority, select the shared `openai-codex` provider for that session.
- Renaming or moving an account keeps its provider ID for main chat, True-MoA and subagents. When multiple accounts share a label, Desktop appends the slot number `(#N)` to control accessible labels and dialog titles while keeping visible button text short, and CLI/slash commands accept a slot number or exact ID. Removing an account retires that ID. After importing it again, explicitly pin the new seat where needed.
- Reconnect the same workspace and member. To change identities, add the replacement as a separate account and move it to the desired position.
- The status bar shows the next account’s remaining five-hour and weekly allowances in that order, for example **GPT 4/4 · → #1 · 25%/84%**. When only one window is available, the chip shows that percentage. Hover to see the pool priority, remaining quotas and any separate main-chat pin or external provider. The CLI labels its percentages as **Used**. Active reserve targets appear above the account list, and quota bars show remaining quota with vertical 5h/7d reserve floor tick markers plus accessible small-text contrast for amber reserve warnings, red 0% exhaustion, and Auto-ping Off states across regular and next-priority cards in both light and dark themes (hover for usage, floor headroom, and reset details). The model picker and low-quota warning use the smaller remaining allowance. When both windows are exhausted the later deadline controls eligibility. A full window without a deadline is rechecked and its last observation holds for up to one hour.
- Automatic redemption defaults to off. When enabled, the plugin requires a Hermes HTTP 429 event identifying the session, request, shared `openai-codex` provider and default model. The shared pool must be the default provider. Opening a session, viewing settings and checking quota only refresh data.
- Before spending one credit in priority order, the owning profile checks every account again. Parked, disconnected, unverified or cooling accounts suspend automation. If all accounts are exhausted and a credit is available, Desktop can suggest **Redeem Reset** for manual confirmation. The plugin rechecks the account after sign-in preparation and verifies automatic eligibility again immediately before sending. Cancelling before dispatch releases only that attempt. After a restart, a reservation can be reclaimed only if it was still preparing to send. Once dispatch is possible, the receipt stays pending until verification.
- If a Reset response is lost, the plugin holds further redemptions and shows the account number. To verify it, re-enable or reconnect that account when ready and refresh its quota. After the previous window deadline and the two-minute check period have both passed, other accounts can resume Auto-ping with fresh readings while redemption stays on hold. A damaged receipt requires a valid state record before automation can resume.
- The 50-event local history records timestamps, slot numbers, availability changes and ping results. Priority changes made through this plugin show the starting and ending slots and the action used (arrows, explicit move, Use Next or Balance). A backup indicator identifies the next eligible slot. Desktop ignores late responses from older snapshots and reuses a complete background refresh response when the pool is idle. Open **Plugin diagnostics** for the backend and Desktop versions, catalog source, default provider and last usage check.

## Usage

- **Desktop UI:** Open **Settings -> Plugins -> Codex Multi-Account** (or click the `GPT` chip on the bottom-right status bar).
- **CLI:**
  ```powershell
  hermes codex-pool status --refresh
  hermes codex-pool login
  hermes codex-pool login --browser --label work-pro
  hermes codex-pool login --device --label work-pro
  hermes codex-pool import-json <path.json> [--label <name>] [--reauth <target>]
  hermes codex-pool balance
  hermes codex-pool reset 1 <model>
  hermes codex-pool redeem-reset 1
  ```
- **Chat Slash Command:**
  - `/codex-pool status [--refresh]`
  - `/codex-pool refresh [id|label|#]` updates one account or all enabled accounts when the target is omitted. For both `refresh` and `reset`, omit the target entirely for the pool. Empty strings and unknown flags return an error.
  - `/codex-pool login [--browser|--device] [--label <name>] [--reauth <target>]`
  - `/codex-pool import-json <path.json> [--label <name>] [--reauth <target>]`
  - `/codex-pool balance`
  - `/codex-pool use <id|label|#>`
  - `/codex-pool move <id|label|#> <slot_number>` accepts slots from 1 through the current account count.
  - `/codex-pool activate [openai-codex|codex-<seat>] [model]`
  - `/codex-pool park <id|label|#>` / `/codex-pool unpark <id|label|#>`
  - `/codex-pool reset [id|label|#] [model]` clears just the specified model when both arguments are given. A bare reset clears all cooldowns on eligible accounts.
  - `/codex-pool redeem-reset <id|label|#> [--force]`
  - `/codex-pool rename <id|label|#> <new-label>`
  - `/codex-pool remove <id|label|#>` removes a secondary account. Use its exact ID from `status` when labels overlap. Use `park` for a temporary pause.
  - `/codex-pool strategy <fill_first|least_used|round_robin|random>`
  - `/codex-pool providers <on|off>`

## Verification

CI runs the Python suite on Windows and Ubuntu with Python 3.12 and 3.14 against Hermes 1.0.1, 1.0.2 and upstream main. Run it from an environment with Hermes and the [CI dependencies](.github/workflows/ci.yml) available.

```powershell
python tests/test_codex_multi_account.py
```

For Desktop, use Node.js 22 and the pinned test dependencies in the [Desktop job](.github/workflows/ci.yml). The tests mount the plugin in React with a simulated Hermes SDK and synthetic accounts.

```powershell
node --experimental-vm-modules --test tests/desktop.test.cjs tests/market.test.cjs
```

The concurrent move and removal tests cover a Hermes integration detail. The plugin supplies ID-based updates to `persist_pool_entries`, which reads the iterable under the credential store lock in the tested versions. A public Hermes operation to update a row by ID under that lock would remove this dependency.
