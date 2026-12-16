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
_MODULE_TOKEN = object()


def _sync_refresh_owner() -> None:
    SHARED_RUNTIME.refresh_owner = _MODULE_TOKEN
    SHARED_RUNTIME.refresh_dispatch = _schedule_refresh


def _normalize_limited_models(
    limited_model: str | None = None,
    limited_models: list[str] | tuple[str, ...] | None = None,
) -> list[str]:
    models: list[str] = []
    for item in (*(limited_models or ()), limited_model):
        if isinstance(item, str) and item and item not in models:
            models.append(item)
    return models


def _append_unique(target: list[str], items: list[str]) -> None:
    for item in items:
        if item not in target:
            target.append(item)


def _pending_refresh_entry(pending_refreshes: dict[Any, dict[str, Any]], home: Any) -> dict[str, Any]:
    return pending_refreshes.setdefault(
        home,
        {
            "opening": False,
            "full_pool": False,
            "limited_models": [],
            "api_providers": [],
            "owner": _MODULE_TOKEN,
            "dispatch": _schedule_refresh,
        },
    )


def _schedule_refresh(
    *,
    opening: bool = False,
    limited_model: str | None = None,
    limited_models: list[str] | tuple[str, ...] | None = None,
    from_api_call: bool = False,
    provider: str | None = None,
) -> None:
    home = get_hermes_home()
    pending_refreshes = vars(SHARED_RUNTIME).setdefault("pending_refreshes", {})
    incoming_limits = _normalize_limited_models(limited_model, limited_models)
    seat_scoped = bool(from_api_call and isinstance(provider, str) and provider.startswith("codex-"))

    with SHARED_RUNTIME.state_lock:
        if _unloaded.is_set():
            return
        if home in SHARED_RUNTIME.workers:
            entry = _pending_refresh_entry(pending_refreshes, home)
            entry["owner"] = _MODULE_TOKEN
            entry["dispatch"] = _schedule_refresh
            entry["opening"] = bool(entry["opening"] or opening)
            if not from_api_call and not incoming_limits:
                entry["full_pool"] = True
            _append_unique(entry["limited_models"], incoming_limits)
            if from_api_call:
                queue = entry["api_providers"]
                if provider in (None, CODEX_PROVIDER_ID):
                    queue[:] = [provider]
                elif None not in queue and CODEX_PROVIDER_ID not in queue and provider not in queue:
                    queue.append(provider)
            return
        SHARED_RUNTIME.workers.add(home)

    def run() -> None:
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
                if _unloaded.is_set() or get_hermes_home() != home:
                    return
                if seat_scoped:
                    if incoming_limits:
                        entry = _pending_refresh_entry(pending_refreshes, home)
                        entry["owner"] = _MODULE_TOKEN
                        entry["dispatch"] = _schedule_refresh
                        entry["full_pool"] = True
                        _append_unique(entry["limited_models"], incoming_limits)
                    demand_models: list[str] = []
                else:
                    entry = pending_refreshes.get(home)
                    queued_limits: list[str] = []
                    if entry and entry["limited_models"]:
                        queued_limits = list(entry["limited_models"])
                        entry["limited_models"].clear()
                        if not entry["opening"] and not entry["full_pool"] and not entry["api_providers"]:
                            pending_refreshes.pop(home, None)
                    demand_models = list(dict.fromkeys([*incoming_limits, *queued_limits]))
            if demand_models and settings["auto_redeem_reset"]:
                for model_name in demand_models:
                    if _unloaded.is_set():
                        return
                    maybe_redeem_reset(model_name)
            if (
                from_api_call
                and not opening
                and not demand_models
                and not refreshed.get("updated")
                and not refreshed.get("benches_changed")
                and not refreshed.get("errors")
            ):
                return
            get_pool_overview()
        except Exception:
            logger.warning("Codex background quota check failed", exc_info=True)
        finally:
            next_call: tuple[Any, dict[str, Any]] | None = None
            with SHARED_RUNTIME.state_lock:
                SHARED_RUNTIME.workers.discard(home)
                same_owner = SHARED_RUNTIME.refresh_owner is _MODULE_TOKEN
                if get_hermes_home() != home or (_unloaded.is_set() and same_owner):
                    if same_owner:
                        pending_refreshes.pop(home, None)
                else:
                    entry = pending_refreshes.get(home)
                    if entry:
                        dispatch_fn = (
                            entry["dispatch"]
                            if entry.get("owner") is SHARED_RUNTIME.refresh_owner
                            else (getattr(SHARED_RUNTIME, "refresh_dispatch", None) or entry.get("dispatch"))
                        )
                        if entry["full_pool"] or entry["opening"] or entry["limited_models"]:
                            pending_refreshes.pop(home, None)
                            if callable(dispatch_fn):
                                next_call = (
                                    dispatch_fn,
                                    {
                                        "opening": bool(entry["opening"]),
                                        "limited_models": list(entry["limited_models"]),
                                        "from_api_call": False,
                                    },
                                )
                        elif entry["api_providers"]:
                            next_provider = entry["api_providers"].pop(0)
                            if not entry["api_providers"]:
                                pending_refreshes.pop(home, None)
                            if callable(dispatch_fn):
                                next_call = (
                                    dispatch_fn,
                                    {
                                        "from_api_call": True,
                                        "provider": next_provider,
                                    },
                                )
                        else:
                            pending_refreshes.pop(home, None)
            if next_call is not None:
                dispatch_fn, dispatch_kwargs = next_call
                dispatch_fn(**dispatch_kwargs)

    worker = threading.Thread(target=copy_context().run, args=(run,), daemon=True, name="codex-quota-refresh")
    try:
        worker.start()
    except RuntimeError:
        with SHARED_RUNTIME.state_lock:
            SHARED_RUNTIME.workers.discard(home)
            if SHARED_RUNTIME.refresh_owner is _MODULE_TOKEN:
                pending_refreshes.pop(home, None)
        raise


_sync_refresh_owner()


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
    _sync_refresh_owner()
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
