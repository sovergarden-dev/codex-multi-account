# Hermes Marketplace admission

Submit [Codex Multi-Account Monitor](../../market/codex-multi-account-monitor/README.md) as one community listing in the Desktop category. Hermes resolves the catalog's `subdir` inside the pinned repository. The last path component is also the installation folder for a Desktop-only plugin, so the monitor and the full plugin have different IDs. [Catalog schema](https://github.com/NousResearch/hermes-agent/blob/main/plugin-catalog/README.md#entry-schema)

## Package

- [x] Use `market/codex-multi-account-monitor` as the package boundary. The root plugin serves the full Agent and Desktop workflow. The monitor ships one Desktop module, metadata, documentation, screenshots and the license.
- [x] Compare [Account Pool](https://github.com/roqianjas/hermes-account-pool), [Accounts & Limits](https://github.com/Eltaweeel/hermes-accounts-limits) and [Plan Usage](https://github.com/ziadelboshy/hermes-plan-usage). Focus the monitor on independent thresholds and per-account windows. Check the [nine language choices](../../market/codex-multi-account-monitor/README.md#languages), default English and the option to follow Hermes.
- [x] Read only the focused connection and profile's model inventory. Hand sign-in and account management to Hermes. Display alerts at or below each threshold. The full plugin's routing, token import, automatic requests and reset controls stay outside the catalog package.
- [x] Exercise the settings page and status bar, verify the Desktop installer selects just the monitor, and check the [English](../../market/codex-multi-account-monitor/assets/accounts.png) and [Vietnamese](../../market/codex-multi-account-monitor/assets/accounts-vi.png) views with sample accounts.
- [x] Check the local candidate with Hermes validation, desktop-surface checks and the catalog schema. The [per-account API proposal](https://github.com/NousResearch/hermes-agent/issues/137237) is relevant to future account actions. The monitor uses the public inventory response today.

## Submission

- [x] Submit the Desktop package and [banner](../../assets/banner.webp) in [Hermes PR #173158](https://github.com/NousResearch/hermes-agent/pull/173158). The PR adds one catalog entry with the disclosures and screenshots.
- [ ] For each candidate, rerun the [submission checks](https://hermes-agent.nousresearch.com/docs/developer-guide/plugins/catalog-submission) from a fresh clone. Check the Desktop component, ID, version and Core requirement. Verify all media links at the same commit as the package.
- [ ] Verify upstream CI and maintainer approval before confirming the Marketplace listing.
