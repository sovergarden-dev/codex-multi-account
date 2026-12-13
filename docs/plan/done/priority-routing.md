# Priority routing for Codex subscriptions

## Routing contract

Hermes owns the credential used for a request. Fill First uses the earliest eligible slot on the next route resolution. Manual moves and explicit balancing change priority. A pinned seat stays bound to its own identity. A history entry describes an observed change in availability or preference.

## Acceptance

- [x] Exercise six mixed subscriptions, two overlapping sessions, the sequence 1 → 2 → 3 → 2 → 1, manual moves and a fresh process loading the same state.
- [x] Preserve runtime cooldowns, model restrictions, parked accounts and login identity across quota changes.
- [x] Check overlapping refreshes, missing windows, missing deadlines, offline recovery and per-profile background updates.
- [x] Verify manual and opt-in automatic redemption with simulated provider outcomes, including delayed responses and duplicate requests.
- [x] Compare CLI, API, Desktop status, model selection, history and diagnostics with the same fixture.
- [x] Exercise the pinned Hermes revision and prepare compatibility checks for upstream HEAD.
- [x] Confirm the installed Desktop and Gateway together with a real chat after installation.

## Verification scope

The offline checks use synthetic accounts with the Hermes Gateway resolver, the plugin API, the CLI and a React renderer with a simulated Desktop SDK. Provider replies and reset credits are simulated. The reference core is `750c82d8c6ea`. CI also targets upstream main.

On 2026-12-13, Hermes Gateway 1.0.2 restarted cleanly with all 16 runtime files matching the working tree. Desktop and backend both reported plugin 1.3.0. One isolated chat through `openai-codex` returned `POOL_OK` using `gpt-6.3-astra`. The usage record showed one model call, and only the first slot's request count increased. The two-session offline check covered exhaustion and recovery at the next turn.
