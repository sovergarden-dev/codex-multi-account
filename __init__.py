"""Hermes Unified Plugin entry point for `codex-multi-account`."""

from __future__ import annotations

import logging
from typing import Any

from .codex_pool.commands import handle_cli_command, handle_slash_command, setup_cli_subparser
from .codex_pool.oauth_flow import OAUTH_MANAGER
from .codex_pool.service import balance_least_used, read_plugin_settings
from .codex_pool.virtual_providers import deactivate_virtual_providers_in_memory, sync_virtual_providers

logger = logging.getLogger(__name__)


def _on_session_open(**_kwargs: Any) -> None:
    """Promote the least-used healthy Codex account before a new session's first turn when opted in."""
    try:
        settings = read_plugin_settings()
        if settings.get("auto_promote_least_used"):
            balance_least_used(refresh_if_stale=True)
    except Exception:
        logger.debug("codex-multi-account on_session_open balance skipped", exc_info=True)


def _on_plugin_unload() -> None:
    OAUTH_MANAGER.cancel_all()
    deactivate_virtual_providers_in_memory()


def register(ctx: Any) -> None:
    ctx.register_hook("on_session_open", _on_session_open)
    ctx.register_command(
        "codex-pool",
        handle_slash_command,
        description="Manage multiple ChatGPT/Codex OAuth accounts, quotas, banked resets, rotation strategy, and virtual model seats",
        args_hint="[status|login|import-json|refresh|balance|use|move|activate|park|unpark|reset|redeem-reset|rename|remove|strategy|providers]",
    )
    if hasattr(ctx, "register_cli_command"):
        ctx.register_cli_command(
            "codex-pool",
            help="Manage multiple ChatGPT/Codex OAuth accounts in the Hermes credential pool",
            setup_fn=setup_cli_subparser,
            handler_fn=handle_cli_command,
        )
    if hasattr(ctx, "on_unload"):
        ctx.on_unload(_on_plugin_unload)

    if getattr(ctx, "plugin_id", "") != "hermes_validate_probe_plugin":
        sync_virtual_providers()
