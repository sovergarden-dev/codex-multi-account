# Hermes Marketplace admission

Submit [Codex Multi-Account Monitor](../../market/codex-multi-account-monitor/README.md) as one community listing in the Desktop category. Hermes resolves the catalog's `subdir` inside the pinned repository. The last path component is also the installation folder for a Desktop-only plugin, so the monitor and the full plugin have different IDs. [Catalog schema](https://github.com/NousResearch/hermes-agent/blob/main/plugin-catalog/README.md#entry-schema)

## Package

- [x] Use `market/codex-multi-account-monitor` as the package boundary. The root plugin serves the full Agent and Desktop workflow. The monitor ships one Desktop module, metadata, documentation, screenshots and the license.
- [x] Compare [Account Pool](https://github.com/roqianjas/hermes-account-pool), [Accounts & Limits](https://github.com/Eltaweeel/hermes-accounts-limits) and [Plan Usage](https://github.com/ziadelboshy/hermes-plan-usage). Focus the monitor on two independent per-profile thresholds and per-account windows in English and Vietnamese.
- [x] Read only the focused connection and profile's model inventory. Hand sign-in and account management to Hermes. Display alerts at or below each threshold. The full plugin's routing, token import, automatic requests and reset controls stay outside the catalog package.
- [x] Exercise the settings page and status bar, verify the Desktop installer selects just the monitor, and check the [English](../../market/codex-multi-account-monitor/assets/accounts.png) and [Vietnamese](../../market/codex-multi-account-monitor/assets/accounts-vi.png) views with sample accounts.
- [x] Check the local candidate with Hermes validation, desktop-surface checks and the catalog schema. The [per-account API proposal](https://github.com/NousResearch/hermes-agent/issues/137237) is relevant to future account actions. The monitor uses the public inventory response today.

## Submission

- [ ] After owner approval, select a public commit containing the package and [banner](../../assets/banner.webp). Check that `name`, `version`, `requires_hermes`, the Desktop ID and the subdirectory match. Use the same full commit SHA in the entry and all media links.
- [ ] Rerun the [submission checks](https://hermes-agent.nousresearch.com/docs/developer-guide/plugins/catalog-submission) on that exact subdirectory from a fresh clone. Verify the installer offers the Desktop component and each pinned asset resolves.
- [ ] After approval to submit, propose only `plugin-catalog/codex-multi-account-monitor.yaml` in NousResearch/hermes-agent. Include the disclosures and screenshots, check the upstream CI result and wait for maintainer review.
