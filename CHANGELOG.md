# Changelog

All notable changes to the **Codex Multi-Account** plugin are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Add Codex Multi-Account Monitor as an independent Desktop package for the Hermes catalog. It uses the focused profile’s model inventory to display per-account usage and local threshold alerts.
- Support nine interface languages in Monitor. Start in English, restore saved choices and offer a Follow Hermes setting alongside English, Vietnamese, Simplified Chinese, Japanese, Korean, Spanish, Brazilian Portuguese, French and German.

## [1.6.3] - 2026-12-17

### Added
- Add `reset_runtime_cooldown()` (`codex_pool/service.py`), `classify_runtime_cooldown()` and `clear_runtime_pause()` (`codex_pool/availability.py`), `POST /accounts/{entry_id}/reset-runtime` (`dashboard/plugin_api.py`), and `runtime_cooldown_until`, `runtime_cooldown_provenance`, and `quota.quota_reserved` snapshot fields (`Protocol 10`) so Desktop can lift account-level Hermes runtime pauses with optimistic `expected_until` and `expected_reason` checks (`409 cooldown_changed`) without spending banked Reset credits or clearing model-specific cooldowns.
- Add recovered-quota status gating and notice (`isQuotaHealthyForReset` and `recoveredCooldownNote` in `desktop/plugin.js`) plus provenance-aware `ConfirmDialog` descriptions explaining `legacy_runtime`, `billing`, `auth`, `rate_limit`, and `runtime` cooldowns before clearing.

### Changed
- Simplify Desktop Auto-ping button states (`desktop/plugin.js`) from four states (`WAITING_PING_REASONS` and amber `Wait` removed) to three (`On`, `Paused`, and `Off`; `Đang bật`, `Tạm dừng`, and `Tắt` in Vietnamese), moving the mode, waiting reason, model, and formatted next-check time into button `title` tooltips, `sr-only` `aria-describedby` descriptions, and `Details`.
- Promote **Reset Cooldown** (`Xóa tạm nghỉ` in Vietnamese) from `Details` onto the primary action row of `exhausted` Desktop account cards, styling **Reset Cooldown** as secondary when verified quota has recovered and **Check Quota** as secondary when it has not, and update `README.md` for Protocol 10, runtime cooldown reset conflict checks, and the simplified Auto-ping states.
- Split Codex live model discovery (`_fetch_live_codex_models_result` in `codex_pool/virtual_providers.py`, wrapped by `_fetch_live_codex_models`, and `_CatalogFetchError` in `codex_pool/auto_ping.py`) to surface allowlisted `catalog_auth`, `catalog_rate_limited`, `catalog_unreachable`, and `catalog` error codes through `PingDialog`'s shared `parseApiError` and `pingErrorMeta` parsers (`desktop/plugin.js`).
- Expand test coverage in `tests/test_codex_multi_account.py` (6 new tests covering legacy and protected cooldown markers, runtime reset isolation, conflict guards, active quota/reserve re-application, and Auto-ping catalog error codes) and `tests/desktop.test.cjs` (EN/VI 3-state Auto-ping buttons, `PingDialog` cooldown blocking and 8 IPC/HTTP error cases, primary-row cooldown reset placement, recovered-quota note gating, and `409 cooldown_changed` handling).

### Fixed
- Tighten `_is_rate_limit_shaped()` in `codex_pool/availability.py` to exclude HTTP `401`, `402`, and `403` and `auth`/`auth_permanent` markers, preventing `_reconcile()`, `account_status()`, and `clear_held_quota_runtime()` from automatically clearing `legacy_runtime`, `billing`, `auth`, and `5xx` runtime cooldowns.
- Block `PingDialog` (`desktop/plugin.js`) from requesting `/ping-models` or showing `Retry` when an account is in `exhausted` (`cooldown`), `dead` (`reconnect`), or `parked` status, show localized cooldown guidance while still allowing switching Auto-ping to `Off`, preserve unsaved drafts when returning to `ok`, and offer `Retry` only for retryable errors.
- Pin `time.time` during `ping.configure()` in `test_schedule_rechecks_active_windows_only_with_room_for_two_samples` (`tests/test_codex_multi_account.py`) to eliminate real wall-clock minute-boundary test flakes.

## [1.6.2] - 2026-12-17

### Changed
- Replace static inline sizing and duplicated panel background styles in `desktop/plugin.js` with compiled Tailwind utilities (`bg-(--ui-bg-tertiary)/40`, `max-h-64`, `min-h-64`, `max-w-3xl`, `pb-20`) verified against Desktop's built CSS bundle.
- Split `test_refresh_worker_preserves_turn_open_429_reset_and_reload_queues` into six focused single-behavior tests in `tests/test_codex_multi_account.py` covering active-traffic merges, 429 reset deferral, multi-profile isolation, reload handoffs, worker fault recovery, and per-home virtual seat isolation, and expand `tests/desktop.test.cjs` for duplicate-label control disambiguation, dialog titles, and missing `useI18n` fallback behavior.

### Fixed
- Preserve seat-scoped `codex-<seat>` active-traffic refreshes alongside `opening`, `full_pool`, and `limited_models` passes in `__init__.py` (`_pop_next_pass` and `_queue_pending_refresh`) while coalescing `openai-codex` API checks into full-pool passes.
- Replace process-global refresh ownership in `__init__.py` and `codex_pool/__init__.py` with per-home `refresh_owners`, `refresh_dispatches`, `worker_owners`, `legacy_waiters`, and `owned_homes` (and drop unused `pending_limits`) so loading or unloading one Hermes profile leaves other profiles untouched.
- Drain consecutive same-owner passes inside one worker loop, retain `pending_refreshes` across `unload()`-before-`register()` gaps and multi-hop or legacy reloads via `_drain_only` handoffs, and drain pre-existing queued work immediately in `register()`.
- Isolate `balance_least_used()`, `refresh_quotas()`, per-model `maybe_redeem_reset()`, and `get_pool_overview()` faults, mid-loop `_unloaded` interrupts, and `worker.start()` `RuntimeError` failures in `__init__.py` so remaining `limited_models` and queued passes are re-queued instead of dropped.
- Store per-home `CodexSeatProfile` metadata in `SHARED_RUNTIME.seat_bindings` (`codex_pool/virtual_providers.py`, `codex_pool/__init__.py`) and resolve seat properties and `listed()` by active `HERMES_HOME`, preventing one profile's disable or unload from hiding another profile's matching `codex-<seat>` provider.
- Hoist `useSafeI18n` to module scope and invoke it unconditionally in `ProfileSettings` and `CodexPoolStatusbarChip` (`desktop/plugin.js`) so Desktop settings never trigger conditional React hook calls.
- Adjust `resolveQuotaTone` danger and warning `color-mix` weights (`60%` with `#e4425e` fallback, `55%` with `#b45309` fallback) and unify `--ui-status-warning` fallbacks to `#b45309` in `desktop/plugin.js` so small-text contrast meets WCAG AA (`>= 4.5:1`) on both regular and next-priority cards in light and dark themes.
- Disambiguate duplicate account labels with slot numbers (`(#N)`) via shared `normalizedAccountLabel` and `accountControlLabel` helpers across all `AccountCard` action and reorder `aria-label` attributes, `Details` summaries, and `ProfileSettings` dialog titles while keeping visible button text short.

## [1.6.1] - 2026-12-17

### Changed
- Replace six uncompiled Tailwind utilities (`bg-(--ui-bg-secondary)/40`, `divide-(--ui-stroke-secondary)`, `max-h-60`, `max-w-4xl`, `pb-16`, `min-h-60`) in `desktop/plugin.js` with compiled classes and inline styles, deduplicate dialog max-height classes, and align `plugin.yaml`, `README.md`, and Desktop EN/VI `reserveCaveat` copy on 60s/30s active-traffic reserve polling and full-pool fallback for unmatched or retired `codex-<seat>` slugs.
- Split `test_adaptive_reserve_ttl_and_post_api_request_hook` into focused unit tests (`test_active_traffic_reserve_ttls_and_retry_backoff`, `test_hooks_and_virtual_seat_refresh_targeting`, and `test_refresh_worker_preserves_turn_open_429_reset_and_reload_queues`) and add cold-start hook-order, accessibility, stale `seat_slugs`, 429 queue, and reload regression tests.

### Fixed
- Move `duplicateLabels = useMemo(...)` above the loading and error early returns in `ProfileSettings` (`desktop/plugin.js`) so cold-start mounts and API error transitions do not trigger a React hook-order crash.
- Add `--ui-status-warning` fallback colors and raise contrast for danger, warning, and Auto-ping Off labels in Desktop, include `Pending` in `QuotaBar` `aria-valuetext` when quota is unverified, and disambiguate duplicate-label Auto-ping and Switch button `aria-label` strings with slot numbers.
- Unify `__init__.py` background refresh queuing (`SHARED_RUNTIME.pending_refreshes` and `refresh_owner`) so `post_llm_call` and `on_session_open` are preserved during seat-scoped refreshes, HTTP `429` auto-reset checks retain all distinct limited models and wait for a full-pool refresh after seat-scoped passes, and exiting unloaded workers drain instead of clearing a reloaded module's queue.
- Fall back to a full-pool refresh in `codex_pool/service.py` when a `seat_slugs` entry for a `codex-<seat>` provider references a removed or missing account ID instead of returning `account_not_found`.

## [1.6.0] - 2026-12-17

### Added
- Add high-contrast fixed-width slot rank badges (`#1`, `#2`, ...) and green left-accent highlighting on the active next-priority Desktop account card.
- Add independent 5h and 7d reserve floor tick markers with floor headroom tooltips on Desktop quota bars, plus a compact active reserve policy summary strip above the account list.

### Changed
- Restructure Desktop account cards into a compact 3-tier layout (2-tier for off/parked accounts), moving Auto-ping logs, technical metadata (`id`, turns served, exact timestamps), model cooldown rows, and secondary actions into a collapsible `Details` (`Chi tiết`) panel.
- Style subscription plan labels as subtle secondary text, hide redundant Pool Slot badges completely and virtual-seat badges when `expose_account_providers` is disabled, and drop contradictory backup suffix text from active next-priority card badges.
- Tighten Desktop header, `ChatModelBanner`, pool-order summary, and settings row spacing by removing raw config dot-path hints from setting descriptions, and clarify `ping.weekly` copy (`Waiting for weekly quota` / `Chờ hạn mức tuần`) to reflect weekly reserve waits.
- Tighten active-traffic `post_api_request` quota polling (`codex_pool/availability.py`, `codex_pool/service.py`, `__init__.py`) to 60s when any reserve floor is enabled and 30s when approaching the floor while keeping idle/Desktop/auto-ping TTLs unchanged, and scope virtual-seat `codex-<seat>` traffic to that seat.

### Fixed
- Hide misleading green quota bars on HTTP 401 (`dead`) and off/parked Desktop account cards, moving any stale cached quota reading into `Details` marked as unverified.
- Unify duplicated HTTP 401 error messages on `dead` Desktop account cards into a single inline remediation banner.
- Stop highlighting the Auto-ping button on `dead` or `parked` accounts and replace the bright amber fill with a neutral bordered labeled control using semantic state indicators.
- Distinguish amber reserve-floor warning and headroom bars from red `0%` exhaustion and muted unverified (`Pending`) quota meters in Desktop.

## [1.5.1] - 2026-12-17

### Changed
- Register Hermes `post_api_request` hook and tighten `inspect_quota` polling to 1 minute within 15 percentage points of an enabled reserve floor, updating Desktop and `README.md` caveats to document single-turn tool-loop credential pinning in Hermes 1.0.3.
- Recompute pending Auto-ping `weekly` wait schedules immediately when reserve settings change, and share pause-precedence ordering between `account_status` and `_reconcile`.

### Fixed
- Preserve longer native cooldowns behind shorter proactive reserve markers by tracking `cleared_at` provenance, retaining non-reset held snapshots on natural marker expiry, and extending the disk marker deadline to cover the masked native cooldown.
- Mask probe-clearable `402 billing` cooldowns matching Hermes's classifier under active reserve floors while still preventing `clear_held_quota_runtime` from dropping billing cooldowns on reset redemption.
- Keep active `quota_reserved` windows protected across partial usage snapshots, reconcile pauses after `_prepare_entry_token` OAuth refreshes, validate `state.json` before writing reserve settings with rollback on reconciliation errors, read reserve policy inside `locked_pool()` across refresh and Auto-ping dispatch paths, and expose `quota.quota_exhausted` so Desktop reset dialogs do not require Force when a window already reached 100%.
- Pin fake clock timestamps before configuring accounts in `test_ping_blocks_unsafe_accounts_and_conflicting_updates` to eliminate sub-second Windows timer flakiness.

## [1.5.0] - 2026-12-16

### Added
- Configurable independent 5h (`reserve_5h_enabled`, `reserve_5h_pct`) and 7d (`reserve_7d_enabled`, `reserve_7d_pct`) quota reserve floors (`1` to `99` remaining %, off and `10%` by default), pausing eligible accounts (`quota_reserved`) with probe-immune `503 proactive_window_pause` markers without burning banked resets (`100%` only).
- Protocol 9 Desktop UI controls (`ReserveSettingRow` with draft-then-commit validation), `Reserved` status/header badges, reserve-adjusted status-bar and meter warning thresholds, CLI `RESERVED` indicators, and Auto-ping weekly/5h reserve scheduling awareness.

### Fixed
- Preserve native Hermes cooldown provenance (`last_error_code`, `last_error_reason`, `last_error_message`, `failure_reason`, `cooldown_kind`, `transient_strikes`, `transient_at`) in sibling `state["runtime_meta"]` across parks, 401 pauses, and proactive quota pauses, with two-phase crash-safe writes, principal-change/DEAD/external-clear cleanup, and conservative fallback for legacy numeric-only `runtime_until` state.
- Mask longer native rate-limit cooldowns behind active probe-immune reserve pauses until the reserve window clears, preventing Hermes background probes from reopening a reserved account prematurely.

## [1.4.1] - 2026-12-16

### Fixed
- Pull a waiting Auto-ping check forward when a fresh quota reading shows the weekly or five-hour window recovered early, so an account no longer stays idle until a stale weekly deadline. The five-hour gap after an attempt, pending verification, Reset receipts, pauses and schedules stay in force.
- Log the stage, HTTP status, stream event type, error code and elapsed time when an Auto-ping request is limited, fails or cannot be confirmed. The log never includes credentials, request contents or raw error text. Confirmation and retry rules are unchanged.
- Cover each Auto-ping quota block in its own test case so every case reaches the quota check and verifies the resulting wait.

## [1.4.0] - 2026-12-16

### Added
- Start browser sign-in from Desktop without opening a tab automatically. Open the link on demand or paste the returned localhost URL from another device in the same dialog.
- Turn accounts on or off while preserving their position, provider ID and cooldowns. Desktop asks before pausing the pinned seat or last eligible account.
- Configure opt-in Auto-ping per account after reset or on a daily schedule. Preview local times and pool limits, pause all pings, and see separate model and quota confirmations.
- Show the expected Fill First slot, model-specific restrictions, reset times, a bounded local history and plugin diagnostics in Desktop.
- Check quota in the background on session open, after turns and when Desktop reaches a reset deadline. Automatic reset redemption is opt-in and requires a fresh check across the entire pool.
- Clear a single model restriction from an account card or with `codex-pool reset <target> <model>`.

### Changed
- Update Desktop and Gateway together for protocol 8. The Gateway checks the displayed account order, the reasons for switching off a pinned or last eligible account, and the selected seat and model before saving.
- Reuse complete action responses in Settings and the command palette. Recheck overdue quota when Desktop becomes visible and show the number of eligible accounts with unverified quota.
- Keep Auto-ping drafts during a pool pause or a settings conflict. Preview the selected model and schedule together and retry temporary preview errors without losing edits.
- Show when Auto-ping can next run, with the five-hour minimum and skipped slots reflected in the preview.
- Show the saved and proposed Auto models together when they differ, refresh open schedule previews on pool changes, and report mixed quota results in both languages.
- Record the source and slot numbers of priority changes separately from fallback selection. Reuse complete quota responses across Desktop views.
- Label CLI percentages as used and distinguish pool priority, pinned chats and external providers in the Desktop quota tooltip.
- Default new Auto-ping configurations to Auto, show the verified model in the picker and enable with Save. Preserve existing manual selections.
- Highlight enabled accounts in green and active Auto-ping in amber. Show shorter quota labels, remaining allowances and relative times in the selected language.
- Show remaining five-hour and weekly quota side by side in the GPT status bar, with window labels on hover and a single percentage when only one window is reported.
- Count enabled accounts in readiness indicators and group removal, renaming and limit controls under **More actions**.
- Reuse registered providers across ordinary status reads and refresh them when the account, profile, model catalog or availability changes.
- Keep Fill First priority stable through quota exhaustion and recovery. Manual moves and explicit balancing still change priority.
- Require Hermes 1.0.1 for order-preserving credential updates. Exercise 1.0.1, 1.0.2 and upstream main on Windows and Ubuntu with Python 3.12 and 3.14, plus React interaction tests on Node.js 22.
- Limit automatic redemption to an identified HTTP 429 request for the default shared Codex provider and model. Show a manual option when all accounts are exhausted.
- Synchronize virtual providers and notify Desktop once per login or JSON batch. Localize command palette actions, quota errors and sign-in feedback.
- Recommend the top-ranked live Codex model in `codex_pool.service._recommended_codex_model()` instead of preferring `gpt-6-sol` when newer models lead the catalog.

### Fixed
- Restore the local park marker when a concurrent Hermes pool change interrupts unparking, map pool write conflicts and persistence failures to HTTP 409 and 503 in the Desktop API, and report them cleanly in the CLI and slash commands.
- Resolve borrowed credential pool roots and transient cooldown backoffs through a single compatibility layer in `codex_pool/availability.py` so the plugin works cleanly across Hermes 1.0.x and the `agent.credential_pool` package split on upstream `main` with zero plugin-validator warnings.
- Clarify when Fill First takes effect across Desktop and docs: it applies to new shared Codex chats and the next Messaging Gateway turn, while already-open Desktop or TUI tabs may stay on their current account until rebuilt or rotated by Hermes.
- Recover a rejected quota check with one targeted credential renewal. Keep persistent HTTP 401 accounts paused in pool eligibility until re-authenticated or re-verified, back off automatic quota rechecks for 30 minutes, and surface re-auth status in the Desktop header, status chip, and account card.
- Fix Desktop sign-in dialog dropdown clipping, localized browser/device sign-in expiry messages, auto-locale Settings toast language, IME composition Enter handling in manual callback paste, instant post-confirm processing state with stale-poll protection, and same-account re-auth guidance.
- Reject conflicting Auto-ping edits from stale windows and preserve pending checks on identical retries.
- Protect schedules, labels and Reset receipts when profile state cannot be read. Recover abandoned preparations while holding attempts that may have reached the provider.
- Keep an account out of rotation if re-enabling fails. Verify the saved order by ID and report history write failures separately.
- Reject empty command targets, unexpected flags and out-of-range moves. Preserve numeric suffixes on long duplicate labels and read legacy off values correctly.
- Recheck a late five-hour window when the remaining scheduled interval allows both idle readings.
- Recheck Reset ownership and account eligibility immediately before dispatch. Release cancelled reservations while retaining holds for uncertain responses.
- Keep account switches and Auto-ping controls in place, allow re-enabling a pinned seat, and preserve runtime deadlines when a park operation is interrupted.
- Ignore stale Desktop snapshots, isolate individual Auto-ping preparation and window errors and accept quota timestamps rounded to the current microsecond.
- Keep uncertain Reset credits on hold while letting other accounts resume eligible pings after the old window expires.
- Count Auto-ping attempts at dispatch and preserve the five-hour hold if a reply is lost.
- Serialize plugin configuration updates and use the same model eligibility in Balance and the dashboard.
- Distinguish skipped and concurrent quota checks from successful reads. Reject empty or missing target IDs.
- Validate an existing Desktop package marker before replacing runtime files.
- Match Desktop account actions by exact ID. Refresh the list when an account disappears, even if another account has the old ID as its label.
- Preserve pending quota checks and scheduled times when saving unchanged Auto-ping settings.
- Use the same off label on account cards and in history. Apply the same cutoff when selecting a scheduled time and sending a ping.
- Recognize a new five-hour window when a small ping still shows 0% used by checking that the reset time stays fixed across two fresh readings.
- Run background Auto-ping in the owning Hermes profile when a multi-profile Gateway starts before the first chat.
- Exclude disabled accounts from forced quota reads. Compare shared quota windows during balancing and explain when missing data prevents a decision.
- Keep Browser PKCE selected when its callback cannot open. Report busy, denied and other socket errors separately in Desktop and the CLI, and request a device code only after an explicit switch.
- Scope Device Code and browser sign-in to the initiating profile and serialize cancellation with the final save.
- Keep existing provider IDs across label collisions and priority changes. Retire removed seats so old pins cannot silently select another account.
- Apply credential changes by ID so quota updates respect concurrent moves and removals in Hermes.
- Reject late pre-reset observations and stale exhausted windows across restarts. Isolate damaged quota records and only balance accounts with verified usage.
- Clear stale JSON selections, ignore out-of-order reads and reject non-string credentials.
- Align CLI readiness with Desktop model eligibility and document the model argument for targeted cooldown resets.
- Stage and verify Agent and Desktop files before installation and restore previous files on replacement errors.
- Use the supported `fetch-depth` input for the Hermes checkout and run the CI actions on their native Node.js 24 runtime.
- Preserve independent model and runtime cooldowns when parking accounts, resuming or clearing a quota pause.
- Reject a different account or workspace during targeted sign-in and JSON import.
- Merge overlapping quota refreshes by account, reject empty snapshots and use unrounded usage for eligibility.
- Invalidate pre-redemption quota immediately and guard against repeated reset requests after an uncertain result.
- Install Hermes core runtime dependencies (`ruamel.yaml`, `python-dotenv`, `requests`, `rich`, `packaging`) in `.github/workflows/ci.yml` so the sandboxed acceptance suite runs cleanly against current `hermes-agent`.

## [1.3.0] - 2026-12-13

### Added
- Add JSON File and Paste JSON account import (single or bulk, supporting Codex CLI `tokens`, flat snake/camelCase, 9Router `providerConnections`/`data`, and `accounts` containers while rejecting encrypted vault payloads) across `codex_pool/oauth_flow.py`, `codex_pool/service.py`, `POST /accounts/import-json`, Desktop `AddAccountDialog`, and `/codex-pool import-json` CLI and slash commands.

### Changed
- Align Codex model discovery and the Chat Model switcher (`codex_pool/virtual_providers.py`, `codex_pool/service.py`, `desktop/plugin.js`) with Hermes's live account-verified catalog (`$HERMES_HOME/provider_models_cache.json` and `client_version=99.0.0`/`0.0.0` probes), widen available selector models to 40 entries, exclude retired slugs (`gpt-5.4`, `gpt-5.4-mini`, `gpt-5.5`, `gpt-5.3-codex-spark`), and align `-900k` virtual seat context length to `872,000` tokens.
- Update Hermes v1.0.2 compatibility across identity extraction (`chatgpt_user_id` priority and `json_import` label humanization in `codex_pool/jwt_meta.py`), dynamic `hermes_user_agent()` headers, and `validate_plugin_dir` admission checks.

### Fixed
- Persist `STATUS_EXHAUSTED` rows in `_sync_proactive_quota_benches()` and `park_account()` directly via `persist_pool_entries()` instead of `mark_exhausted_and_rotate()`, preventing synthetic `request_count` increments and `round_robin` priority rotations during administrative park/unpark and quota refreshes.
- Sync `/codex-pool` slash `args_hint` (`__init__.py`) and CLI `argparse` help (`codex_pool/commands.py`) with all `1.2.0` subcommands (`refresh`, `move`, `activate`, `rename`, `remove`).
- Re-arm proactive `proactive_window_pause` cooldowns via `_sync_proactive_quota_benches()` immediately after `unpark_account()`, `reset_account_cooldown()`, and `promote_account()` clear status on a `100%`-exhausted account, returning `"quota_exhausted"` from `unpark_account()`.

## [1.2.0] - 2026-11-21

### Added
- Sync `100%`-used OpenAI quota windows (`7d` / `5h`) proactively into `CredentialPool` cooldowns (`reset_at`) so all four rotation modes (`fill_first`, `least_used`, `round_robin`, `random`) skip `0%` accounts on the first turn without hitting `429` errors, lifting automatically once `reset_at` passes or a banked reset is redeemed.
- Add Main Chat routing status banner and 1-click model activation (`POST /activate-model`, Desktop `Use for Main Chat` bar, Command Palette action, and `/codex-pool activate [provider] [model]`) via `codex_pool.service.activate_chat_model()` using `hermes_cli.config` while clearing stale endpoint keys.
- Register `MODEL_MENU_ROW_AREA` row decorator in `desktop/plugin.js` to display live remaining quota percentages beside `openai-codex` and `codex-<seat>` entries inside the Chat Composer model picker.
- Add full Vietnamese and English UI localization (`ui_language`: `auto` / `vi` / `en` with header quick-toggle), exact local reset wall-clock tooltips on quota bars and badges, `↑` / `↓` multi-account slot reordering (`/codex-pool move`), `<=10%` low-quota amber warning on the status-bar chip, and `.github/workflows/ci.yml` cross-platform CI workflow.

### Changed
- Consolidate post-OAuth quota refresh, virtual seat sync, and event broadcast into `codex_pool.service.complete_oauth_login()` across CLI, slash, and FastAPI login flows, and remove the unused `PLUGIN_PKG_NAME` test constant.

### Fixed
- Hold `_STATE_LOCK` across the read-modify-write `_ensure_seat_map()` block inside `codex_pool.virtual_providers.sync_virtual_providers()` so concurrent first-time seat slug minting cannot clobber concurrent `quota_cache` updates.

## [1.1.0] - 2026-11-18

### Added
- Detect `100%` weekly or session quota exhaustion (`quota_exhausted`) before runtime `429` errors hit, automatically promote a healthy `<100%` pooled account to `#1` during quota refresh, and pause exhausted `codex-<seat>` virtual providers until reset.
- Add per-account banked rate-limit reset redemption (`POST /accounts/{entry_id}/redeem-reset`, Desktop `Redeem Reset (N)` dialog with early-redemption guard, and `/codex-pool redeem-reset <target> [--force]`) backed by `agent.account_usage.redeem_codex_reset_credit`.
- Add interactive CLI and chat OAuth sign-in via `hermes codex-pool login [--browser] [--label <name>] [--reauth <target>]` and `/codex-pool login`.
- Add `Quota Cache Refresh Interval` control to the main Desktop settings page, listen to `plugin.codex-multi-account.settings.changed` for two-way sync with Hermes's `Agent settings` sub-page, and trigger non-blocking background quota refresh when opening stale pool state.
- Add standalone repository structure, `scripts/sync_live.py` SHA-256 deployment helper, and `tests/test_codex_multi_account.py` offline sandboxed acceptance suite.

### Changed
- Humanize generic auth mechanism labels (`device_code`, `loopback_pkce`, `oauth`) automatically using the decoded JWT email prefix (`alice` and `codex-alice`) while preserving explicit user `Rename` overrides.
- Switch per-account quota reads in `codex_pool/service.py` and `CodexSeatProfile.fetch_account_usage` to `fetch_account_usage(..., read_only=True, identity_id=...)` so pool status polls never mutate singleton auth state and populate Hermes's per-identity model-picker cache.
- Update the Desktop status-bar chip to display the tightest remaining window (`min(5h_left, 7d_left)`) and clarify `5h Session Window` copy as `Paused until 7d reset` when OpenAI omits the session window under `100%` weekly exhaustion.

### Fixed
- Clear expired `100%` quota exhaustion states automatically as soon as `session_reset_at` or `weekly_reset_at` passes wall-clock time instead of pinning stale exhaustion until manual refresh.
- Prevent `rename_account` from rewriting the singleton-mirrored `device_code` row's raw source metadata in `auth.json`, persisting primary-slot custom names cleanly in `label_overrides`.

## [1.0.0] - 2026-11-18

### Added
- Initial unified Hermes Agent + Desktop plugin managing multiple ChatGPT / OpenAI Codex OAuth accounts directly in `credential_pool["openai-codex"]`.
- Non-blocking Device Code and Browser PKCE (`localhost:1455` with automatic fallback) OAuth flows with duplicate-principal detection.
- Desktop settings UI (`Settings > Plugins > Codex Multi-Account`), status-bar indicator, Command Palette actions, 5h/7d quota bars, Park/Unpark/Promote/Reset/Rename/Remove controls, and pool selection strategy switcher.
- Toggleable per-account virtual `ProviderProfile` seats (`codex-<seat>`) with pointer-backed `credential_pool` entries for simultaneous assignment across Models, True-MoA, and Subagent Delegation.

[1.5.0]: https://github.com/sovergarden-dev/codex-multi-account/compare/1.4.1...1.5.0
