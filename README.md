# Codex Multi-Account (`codex-multi-account`)

Unified Hermes Agent + Desktop plugin to connect, monitor, rotate, redeem banked resets, and pin multiple ChatGPT / OpenAI Codex OAuth subscriptions (`Plus`, `Pro`, `Team`, `Enterprise`) directly inside Hermes's native `credential_pool["openai-codex"]` with zero external proxy processes and zero duplicated OAuth secrets.

## Features

1. **Multi-Account OAuth Sign-In (`Settings > Plugins > Codex Multi-Account` & `hermes codex-pool login`)**
   - Connect additional ChatGPT accounts via **Device Code** (paste into an Incognito window), **Browser PKCE (`localhost:1455` with automatic fallback to Device Code)**, or **JSON File / Paste JSON** (single or bulk import supporting Codex CLI `tokens`, flat snake/camelCase, 9Router `providerConnections`/`data`, and `accounts` payloads).
   - Sign-in belongs to the Hermes profile that started it. Cancelling a pending sign-in prevents it from saving. If the save already completed, Desktop reports the result.
   - Select a new file to replace the previous import. A read or syntax error clears the selection. Both token fields must be non-empty strings. Successful accounts in a batch share one provider sync and one update notification.
   - Appends independent `PooledCredential` entries into `credential_pool["openai-codex"]` without overwriting your primary connected account.
   - Humanizes generic `device_code` labels automatically using the decoded JWT email prefix (`alice` -> `codex-alice`) and blocks accidental duplicate principals.
2. **Quota-Aware Failover, 5h/7d Bars & Banked Reset Redemption**
   - Checks usage through the Hermes account-usage API in read-only mode. Session open, completed turns and Desktop trigger background checks when cached data expires or a window resets. Failed checks keep the last valid values marked as uncertain.
   - Fill First keeps the saved priority and skips exhausted accounts on the next route resolution. If slots 1 and 2 run out and recover in reverse order, selection follows 1 → 2 → 3 → 2 → 1. Pinned seats stay bound to one account. Round Robin retains Hermes's native reordering behavior.
   - 1-click **Use for Main Chat** routing banner (switches `config.yaml`'s `model` directly to `openai-codex` or a pinned `codex-<seat>`), **Redeem Reset (`N` banked)** per account, **Use Next (`#1`)**, **`↑` / `↓` slot reordering**, **Park / Unpark**, **Reset Cooldown**, **Rename**, **Remove**, **Strategy Switcher**, **Balance Least-Used**, and **Vietnamese / English UI switcher**.
   - Model-aware quota badges, a status chip showing expected priority, separate model cooldowns, a 50-event history and Desktop/Gateway diagnostics. The arrow identifies the next eligible slot for the indicated model. Actual request attribution belongs to Hermes.
3. **Toggleable Per-Account Virtual Model Providers (`expose_account_providers`)**
   - Exposes each healthy, non-exhausted account as its own selectable provider (`codex-<seat>`) across **Models**, **True-MoA** (Proposer / Aggregator), and **Subagent Delegation** while single-use refresh tokens stay lock-serialized in `credential_pool["openai-codex"]`.

## Installation & Sync

Requires Hermes Agent **1.0.1 or later** for credential updates that preserve the owner's order.

1. Close Desktop and stop the Gateway before updating. From the repository root, run
   ```powershell
   python scripts/sync_live.py
   ```
2. The installer stages and checks the runtime files before replacing them. It restores previous files if a replacement fails. For a locked file, close the process holding the file and rerun the command. If restoration also fails, the error lists the files and the recovery directory. After a forced shutdown, rerun the installer before starting Hermes.
3. Start the Gateway and reopen Desktop. Under **Settings → Plugins → Manage plugins**, enable both **Agent** and **Desktop** for `codex-multi-account`.

## Priority and recovery

- After an upgrade, select **Fill First** and use the arrows to restore the order you want, including exhausted accounts. Earlier releases could replace the saved first slot. **Balance** can move a verified, eligible account to the front. If none qualifies, refresh quota and try again. Automatic promotion only applies to the other strategies.
- Choose **Use for Main Chat** with `openai-codex` to route new chats through the shared pool. A session can have its own provider. Use an individual seat to pin a separate model or agent.
- Renaming or moving an account keeps its provider ID for main chat, True-MoA and subagents. For duplicate labels, select a slot number or ID. Removing an account retires that ID. After importing it again, explicitly pin the new seat where needed.
- Reconnect the same workspace and member. To change identities, add the replacement as a separate account and move it to the desired position.
- The shortest available allowance drives the percentage. When both windows are exhausted the later deadline controls eligibility. A full window without a deadline is rechecked and its last observation holds for up to one hour.
- Automatic redemption defaults to off. When enabled, the plugin requires a Hermes HTTP 429 event identifying the session, request, shared `openai-codex` provider and default model. The shared pool must be the default provider. Opening a session, viewing settings and checking quota only refresh data.
- Before spending one credit in priority order, the owning profile checks every account again. Parked, disconnected, unverified or cooling accounts suspend automation. If all accounts are exhausted and a credit is available, Desktop can suggest **Redeem Reset** for manual confirmation.
- An uncertain result blocks another redemption pending verification. The plugin checks later quota observations against the reset time and exhausted windows. Refresh quota to retry a failed check or replace a damaged cache record.
- The local history records timestamps, slot numbers and availability changes. Open **Plugin diagnostics** for the backend and Desktop versions, catalog source, default provider and last usage check.

## Usage

- **Desktop UI:** Open **Settings -> Plugins -> Codex Multi-Account** (or click the `Codex` chip on the bottom-right status bar).
- **CLI:**
  ```powershell
  hermes codex-pool status --refresh
  hermes codex-pool login
  hermes codex-pool login --browser --label work-pro
  hermes codex-pool import-json <path.json> [--label <name>]
  hermes codex-pool balance
  hermes codex-pool reset 1 <model>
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
  - `/codex-pool reset [id|label|#] [model]` clears just the specified model when both arguments are given. A bare reset clears all cooldowns on eligible accounts.
  - `/codex-pool redeem-reset <id|label|#> [--force]`
  - `/codex-pool rename <id|label|#> <new-label>`
  - `/codex-pool strategy <fill_first|least_used|round_robin|random>`
  - `/codex-pool providers <on|off>`

## Verification

CI runs the Python suite on Windows and Ubuntu with Python 3.12 and 3.14 against Hermes 1.0.1, 1.0.2 and upstream main. Run it from an environment with Hermes and the [CI dependencies](.github/workflows/ci.yml) available.

```powershell
python tests/test_codex_multi_account.py
```

For Desktop, use Node.js 22 and the pinned test dependencies in the [Desktop job](.github/workflows/ci.yml). The tests mount the plugin in React with a simulated Hermes SDK and synthetic accounts.

```powershell
node --experimental-vm-modules --test tests/desktop.test.cjs
```

The concurrent move and removal tests cover a Hermes integration detail. The plugin supplies ID-based updates to `persist_pool_entries`, which reads the iterable under the credential store lock in the tested versions. A public Hermes operation to update a row by ID under that lock would remove this dependency.
