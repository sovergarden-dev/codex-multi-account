"""Hermes Unified Plugin entry point for `codex-multi-account`."""

from __future__ import annotations

import logging
import threading
from contextvars import copy_context
from typing import Any

from agent.credential_pool import STRATEGY_FILL_FIRST, get_pool_strategy
from hermes_constants import get_hermes_home

from .codex_pool import CODEX_PROVIDER_ID, SHARED_RUNTIME
from .codex_pool.auto_ping import start_worker
from .codex_pool.commands import handle_cli_command, handle_slash_command, setup_cli_subparser
from .codex_pool.oauth_flow import OAUTH_MANAGER
from .codex_pool.service import StateUnavailable, balance_least_used, get_pool_overview, maybe_redeem_reset, read_plugin_settings, refresh_quotas
from .codex_pool.virtual_providers import deactivate_virtual_providers_in_memory, sync_virtual_providers

logger = logging.getLogger(__name__)


_unloaded = threading.Event()


def _schedule_refresh(*, opening=False, limited_model=None, from_api_call=False, provider=None):
    home = get_hermes_home()
    pending_api = vars(SHARED_RUNTIME).setdefault("pending_api_providers", {})
    with SHARED_RUNTIME.state_lock:
        if _unloaded.is_set():
            return
        if home in SHARED_RUNTIME.workers:
            if limited_model:
                SHARED_RUNTIME.pending_limits[home] = limited_model
            if from_api_call:
                queue = pending_api.setdefault(home, [])
                if provider in (None, CODEX_PROVIDER_ID):
                    queue[:] = [provider]
                elif None not in queue and CODEX_PROVIDER_ID not in queue and provider not in queue:
                    queue.append(provider)
            return
        SHARED_RUNTIME.workers.add(home)

    def run():
        try:
            if get_hermes_home() != home or _unloaded.is_set():
                return
            settings = read_plugin_settings()
            refresh_kwargs = {"active_traffic": True, "provider": provider} if from_api_call else {}
            refreshed = (refresh_quotas(**refresh_kwargs) or {}).get("data") or {}
            if _unloaded.is_set():
                return
            strategy = get_pool_strategy(CODEX_PROVIDER_ID) or STRATEGY_FILL_FIRST
            if opening and settings["auto_promote_least_used"] and strategy != STRATEGY_FILL_FIRST:
                balance_least_used()
            with SHARED_RUNTIME.state_lock:
                demand = SHARED_RUNTIME.pending_limits.pop(home, limited_model)
            if demand and settings["auto_redeem_reset"]:
                maybe_redeem_reset(demand)
            if (
                from_api_call
                and not opening
                and not demand
                and not refreshed.get("updated")
                and not refreshed.get("benches_changed")
                and not refreshed.get("errors")
            ):
                return
            get_pool_overview()
        except Exception:
            logger.warning("Codex background quota check failed", exc_info=True)
        finally:
            with SHARED_RUNTIME.state_lock:
                SHARED_RUNTIME.workers.discard(home)
                if _unloaded.is_set() or get_hermes_home() != home:
                    SHARED_RUNTIME.pending_limits.pop(home, None)
                    pending_api.pop(home, None)
                    pending_limit = None
                    has_pending_api = False
                    next_provider = None
                else:
                    pending_limit = SHARED_RUNTIME.pending_limits.pop(home, None)
                    queue = pending_api.get(home)
                    has_pending_api = bool(queue)
                    next_provider = queue.pop(0) if queue else None
                    if queue is not None and not queue:
                        pending_api.pop(home, None)
            if pending_limit or has_pending_api:
                _schedule_refresh(
                    limited_model=pending_limit,
                    from_api_call=has_pending_api,
                    provider=next_provider if has_pending_api else None,
                )

    worker = threading.Thread(target=copy_context().run, args=(run,), daemon=True, name="codex-quota-refresh")
    try:
        worker.start()
    except RuntimeError:
        with SHARED_RUNTIME.state_lock:
            SHARED_RUNTIME.workers.discard(home)
            SHARED_RUNTIME.pending_limits.pop(home, None)
            pending_api.pop(home, None)
        raise


def _on_session_open(**_kwargs: Any) -> None:
    _schedule_refresh(opening=True)


def _after_turn(**_kwargs: Any) -> None:
    _schedule_refresh()


def _after_api_request(*, provider=None, **_kwargs: Any) -> None:
    if provider == CODEX_PROVIDER_ID or (isinstance(provider, str) and provider.startswith("codex-")):
        _schedule_refresh(from_api_call=True, provider=provider)


def _on_request_error(*, provider=None, model=None, status_code=None, session_id=None, api_request_id=None, **_kwargs):
    if provider == CODEX_PROVIDER_ID and status_code == 429 and model and session_id and api_request_id:
        _schedule_refresh(limited_model=model)


def _on_plugin_unload() -> None:
    _unloaded.set()
    OAUTH_MANAGER.cancel_all()
    deactivate_virtual_providers_in_memory()


def register(ctx: Any) -> None:
    _unloaded.clear()
    ctx.register_hook("on_session_open", _on_session_open)
    ctx.register_hook("post_llm_call", _after_turn)
    ctx.register_hook("post_api_request", _after_api_request)
    ctx.register_hook("api_request_error", _on_request_error)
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
        try:
            sync_virtual_providers()
        except StateUnavailable as exc:
            logger.warning("%s", exc)
        start_worker(ctx)
