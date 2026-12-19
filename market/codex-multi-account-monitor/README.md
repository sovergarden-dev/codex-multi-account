# Codex Multi-Account Monitor

Compare your Codex accounts in Hermes Desktop. See the remaining five-hour and weekly allowances side by side, check reset times in your local time zone and spot low balances in the status bar.

![Three sample accounts with separate five-hour and weekly alerts](assets/accounts.png)

[Tiếng Việt](assets/accounts-vi.png) · [MIT license](LICENSE)

## Get started

1. Use Hermes Desktop with Hermes Agent 1.0.1 or later. In **Settings → Providers → Accounts**, connect your Codex accounts through Hermes.
2. Open **Settings → Plugins → Codex Multi-Account Monitor**. The page follows the profile of the focused chat. **Manage accounts** opens Hermes’s own provider settings.
3. Set the two percentages and choose **Save alerts**. A balance at or below either threshold triggers a visual warning. Defaults are 9% for five hours and 6% for the week. Each threshold accepts whole numbers from 1 to 99.
4. Click the **Codex** status indicator to reopen the page. Use the language menu next to **Refresh** to change the interface.

## Languages

The monitor starts in **English** and remembers your selection across profiles. The menu offers English, Tiếng Việt, Español, Français, Deutsch, Português (Brasil), 简体中文, 日本語 and 한국어. Alert counts, percentages and local reset times follow the selected language.

Choose **Follow Hermes** to use the app language when available. Unsupported app languages fall back to English. Switching languages keeps unsaved threshold edits in place.

## Reading the indicators

Each row corresponds to one account reported by Hermes. The percentages show the remaining balance. The thin mark on a bar is the warning threshold. Row numbers follow the order in Hermes.

- **Low quota** means at least one window reached its alert threshold. The alert count also includes accounts Hermes marks as limited or needing sign-in.
- **Above thresholds** requires current readings for both windows. **Partial data** means only one window is available. **Awaiting data** means Hermes has yet to return a current reading. Try **Refresh** after a few seconds.
- **Limited** can also mean a cooldown. A reset time appears when Hermes supplies one.

Alerts are informational. Hermes owns sign-in and routing. A request can still consume quota past the warning threshold.

## Data and permissions

The Desktop widget requests the focused profile’s model inventory through the Hermes SDK (`model.options`). It reads account labels, availability, quota windows and reset times. The view checks periodically while mounted and visible, and on refresh. Hermes may contact configured providers to refresh its usage cache.

The plugin stores its language choice and per-connection, per-profile alert thresholds in local Desktop plugin storage. Usage data stays in memory. The plugin has no Python backend, direct provider requests, credential access, model calls, reset redemption, shell commands, telemetry or background service. Screenshots use sample data.

## Install from a checkout

For local testing, copy the `desktop` folder from this package to a fresh `desktop-plugins/codex-multi-account-monitor` directory in the Hermes application home. The installed file is `desktop-plugins/codex-multi-account-monitor/plugin.js`. Rescan plugins in Desktop and enable the monitor. The repository root contains a separate full-featured plugin with a different ID.
