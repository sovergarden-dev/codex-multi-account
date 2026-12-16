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
owned_homes: set[Any] = set()


def _runtime_maps() -> tuple[dict[Any, Any], dict[Any, Any], dict[Any, Any], dict[Any, dict[str, Any]], set[Any]]:
    rt = vars(SHARED_RUNTIME)
    return (
        rt.setdefault("refresh_owners", {}),
        rt.setdefault("refresh_dispatches", {}),
        rt.setdefault("worker_owners", {}),
        rt.setdefault("pending_refreshes", {}),
        rt.setdefault("legacy_waiters", set()),
    )


def _sync_refresh_owner(home: Any | None = None) -> None:
    target = get_hermes_home() if home is None else home
    refresh_owners, refresh_dispatches, _, _, _ = _runtime_maps()
    with SHARED_RUNTIME.state_lock:
        owned_homes.add(target)
        refresh_owners[target] = _MODULE_TOKEN
        refresh_dispatches[target] = _schedule_refresh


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


def _pending_refresh_entry(
    pending_refreshes: dict[Any, dict[str, Any]],
    home: Any,
    *,
    owner_token: Any = _MODULE_TOKEN,
    dispatch_fn: Any = None,
) -> dict[str, Any]:
    return pending_refreshes.setdefault(
        home,
        {
            "opening": False,
            "full_pool": False,
            "limited_models": [],
            "api_providers": [],
            "owner": owner_token,
            "dispatch": dispatch_fn or _schedule_refresh,
        },
    )


def _queue_pending_refresh(
    pending_refreshes: dict[Any, dict[str, Any]],
    home: Any,
    *,
    opening: bool = False,
    full_pool: bool = False,
    limited_models: list[str] | tuple[str, ...] = (),
    from_api_call: bool = False,
    provider: str | None = None,
    owner_token: Any = _MODULE_TOKEN,
    dispatch_fn: Any = None,
) -> None:
    entry = _pending_refresh_entry(pending_refreshes, home, owner_token=owner_token, dispatch_fn=dispatch_fn)
    entry["owner"] = owner_token
    entry["dispatch"] = dispatch_fn or _schedule_refresh
    entry["opening"] = bool(entry["opening"] or opening)
    if full_pool:
        entry["full_pool"] = True
    _append_unique(entry["limited_models"], list(limited_models))
    if from_api_call:
        queue = entry["api_providers"]
        if provider in (None, CODEX_PROVIDER_ID):
            queue[:] = [provider]
        elif None not in queue and CODEX_PROVIDER_ID not in queue and provider not in queue:
            queue.append(provider)


def _pop_next_pass(pending_refreshes: dict[Any, dict[str, Any]], home: Any) -> dict[str, Any] | None:
    entry = pending_refreshes.get(home)
    if not entry:
        return None
    api_providers = entry["api_providers"]
    has_full_api = any(p in (None, CODEX_PROVIDER_ID) for p in api_providers)
    if entry["opening"] or entry["full_pool"] or entry["limited_models"]:
        pass_spec = {
            "opening": bool(entry["opening"]),
            "full_pool": bool(entry["full_pool"]),
            "incoming_limits": list(entry["limited_models"]),
            "from_api_call": has_full_api,
            "provider": None,
        }
        entry["opening"] = False
        entry["full_pool"] = False
        entry["limited_models"].clear()
        if has_full_api:
            api_providers.clear()
        if not api_providers:
            pending_refreshes.pop(home, None)
        return pass_spec
    if api_providers:
        next_provider = api_providers.pop(0)
        if not api_providers:
            pending_refreshes.pop(home, None)
        return {
            "opening": False,
            "full_pool": False,
            "incoming_limits": [],
            "from_api_call": True,
            "provider": next_provider,
        }
    pending_refreshes.pop(home, None)
    return None


def _schedule_refresh(
    *,
    opening: bool = False,
    full_pool: bool = False,
    limited_model: str | None = None,
    limited_models: list[str] | tuple[str, ...] | None = None,
    from_api_call: bool = False,
    provider: str | None = None,
    _drain_only: bool = False,
) -> None:
    home = get_hermes_home()
    refresh_owners, refresh_dispatches, worker_owners, pending_refreshes, legacy_waiters = _runtime_maps()
    incoming_limits = _normalize_limited_models(limited_model, limited_models)
    incoming_full_pool = bool(full_pool or (not from_api_call and not incoming_limits and not _drain_only))

    forward_dispatch = None
    initial_pass: dict[str, Any] | None = None
    spawn_legacy_waiter = False

    with SHARED_RUNTIME.state_lock:
        if _drain_only:
            current_owner = refresh_owners.get(home)
            if current_owner is not _MODULE_TOKEN:
                candidate = refresh_dispatches.get(home)
                if current_owner is not None and callable(candidate) and candidate is not _schedule_refresh:
                    forward_dispatch = candidate
            elif _unloaded.is_set():
                return
            elif home in SHARED_RUNTIME.workers:
                if worker_owners.get(home) is None and home not in legacy_waiters and home in pending_refreshes:
                    legacy_waiters.add(home)
                    spawn_legacy_waiter = True
            else:
                initial_pass = _pop_next_pass(pending_refreshes, home)
                if initial_pass is None:
                    return
                SHARED_RUNTIME.workers.add(home)
                worker_owners[home] = _MODULE_TOKEN
        else:
            if _unloaded.is_set():
                return
            owned_homes.add(home)
            refresh_owners[home] = _MODULE_TOKEN
            refresh_dispatches[home] = _schedule_refresh
            if home in SHARED_RUNTIME.workers:
                _queue_pending_refresh(
                    pending_refreshes,
                    home,
                    opening=opening,
                    full_pool=incoming_full_pool,
                    limited_models=incoming_limits,
                    from_api_call=from_api_call,
                    provider=provider,
                    owner_token=_MODULE_TOKEN,
                    dispatch_fn=_schedule_refresh,
                )
                if worker_owners.get(home) is None and home not in legacy_waiters:
                    legacy_waiters.add(home)
                    spawn_legacy_waiter = True
            else:
                SHARED_RUNTIME.workers.add(home)
                worker_owners[home] = _MODULE_TOKEN
                initial_pass = {
                    "opening": bool(opening),
                    "full_pool": incoming_full_pool,
                    "incoming_limits": incoming_limits,
                    "from_api_call": bool(from_api_call),
                    "provider": provider,
                }

    if forward_dispatch is not None:
        forward_dispatch(_drain_only=True)
        return

    if spawn_legacy_waiter:
        def wait_for_legacy() -> None:
            handoff_dispatch = None
            try:
                while not _unloaded.is_set():
                    with SHARED_RUNTIME.state_lock:
                        still_waiting = home in SHARED_RUNTIME.workers and worker_owners.get(home) is None
                    if not still_waiting or _unloaded.wait(0.05):
                        break
                with SHARED_RUNTIME.state_lock:
                    if refresh_owners.get(home) in (None, _MODULE_TOKEN):
                        legacy_waiters.discard(home)
                    if home not in pending_refreshes:
                        return
                    if _unloaded.is_set() and refresh_owners.get(home) in (None, _MODULE_TOKEN):
                        return
                    candidate = refresh_dispatches.get(home)
                    if callable(candidate):
                        handoff_dispatch = candidate
            finally:
                with SHARED_RUNTIME.state_lock:
                    if refresh_owners.get(home) in (None, _MODULE_TOKEN):
                        legacy_waiters.discard(home)
            if handoff_dispatch is not None:
                handoff_dispatch(_drain_only=True)

        waiter = threading.Thread(target=copy_context().run, args=(wait_for_legacy,), daemon=True, name="codex-quota-refresh")
        try:
            waiter.start()
        except RuntimeError:
            with SHARED_RUNTIME.state_lock:
                legacy_waiters.discard(home)
            raise
        return

    if initial_pass is None:
        return

    def run() -> None:
        current_pass: dict[str, Any] | None = initial_pass
        requeued_failed_pass = False
        try:
            while current_pass is not None:
                pass_opening = bool(current_pass["opening"])
                pass_full_pool = bool(current_pass["full_pool"])
                pass_limits = list(current_pass["incoming_limits"])
                pass_from_api = bool(current_pass["from_api_call"])
                pass_provider = current_pass["provider"]
                seat_scoped = bool(pass_from_api and isinstance(pass_provider, str) and pass_provider.startswith("codex-"))

                if get_hermes_home() != home:
                    break
                if _unloaded.is_set():
                    with SHARED_RUNTIME.state_lock:
                        _queue_pending_refresh(
                            pending_refreshes,
                            home,
                            opening=pass_opening,
                            full_pool=pass_full_pool,
                            limited_models=pass_limits,
                            from_api_call=pass_from_api,
                            provider=pass_provider,
                            owner_token=refresh_owners.get(home, _MODULE_TOKEN),
                            dispatch_fn=refresh_dispatches.get(home, _schedule_refresh),
                        )
                    break

                refreshed: dict[str, Any] = {}
                settings: dict[str, Any] = {}
                try:
                    settings = read_plugin_settings()
                    refresh_kwargs = {"active_traffic": True, "provider": pass_provider} if pass_from_api else {}
                    refreshed = (refresh_quotas(**refresh_kwargs) or {}).get("data") or {}
                except Exception:
                    logger.warning("Codex background quota check failed", exc_info=True)
                    if pass_limits:
                        with SHARED_RUNTIME.state_lock:
                            _queue_pending_refresh(
                                pending_refreshes,
                                home,
                                limited_models=pass_limits,
                                owner_token=refresh_owners.get(home, _MODULE_TOKEN),
                                dispatch_fn=refresh_dispatches.get(home, _schedule_refresh),
                            )
                        requeued_failed_pass = True
                        break
                    with SHARED_RUNTIME.state_lock:
                        if _unloaded.is_set() or get_hermes_home() != home or refresh_owners.get(home) is not _MODULE_TOKEN:
                            break
                        current_pass = _pop_next_pass(pending_refreshes, home)
                    continue

                if _unloaded.is_set() or get_hermes_home() != home:
                    if get_hermes_home() == home and pass_limits:
                        with SHARED_RUNTIME.state_lock:
                            _queue_pending_refresh(
                                pending_refreshes,
                                home,
                                full_pool=seat_scoped,
                                limited_models=pass_limits,
                                owner_token=refresh_owners.get(home, _MODULE_TOKEN),
                                dispatch_fn=refresh_dispatches.get(home, _schedule_refresh),
                            )
                    break

                strategy = get_pool_strategy(CODEX_PROVIDER_ID) or STRATEGY_FILL_FIRST
                if pass_opening and settings["auto_promote_least_used"] and strategy != STRATEGY_FILL_FIRST:
                    try:
                        balance_least_used()
                    except Exception:
                        logger.warning("Codex auto-balance failed", exc_info=True)

                with SHARED_RUNTIME.state_lock:
                    if _unloaded.is_set() or get_hermes_home() != home:
                        if get_hermes_home() == home and pass_limits:
                            _queue_pending_refresh(
                                pending_refreshes,
                                home,
                                full_pool=seat_scoped,
                                limited_models=pass_limits,
                                owner_token=refresh_owners.get(home, _MODULE_TOKEN),
                                dispatch_fn=refresh_dispatches.get(home, _schedule_refresh),
                            )
                        break
                    if seat_scoped:
                        if pass_limits:
                            _queue_pending_refresh(
                                pending_refreshes,
                                home,
                                full_pool=True,
                                limited_models=pass_limits,
                                owner_token=refresh_owners.get(home, _MODULE_TOKEN),
                                dispatch_fn=refresh_dispatches.get(home, _schedule_refresh),
                            )
                        demand_models: list[str] = []
                    else:
                        entry = pending_refreshes.get(home)
                        queued_limits: list[str] = []
                        if entry and entry["limited_models"]:
                            queued_limits = list(entry["limited_models"])
                            entry["limited_models"].clear()
                            if not entry["opening"] and not entry["full_pool"] and not entry["api_providers"]:
                                pending_refreshes.pop(home, None)
                        demand_models = list(dict.fromkeys([*pass_limits, *queued_limits]))

                interrupted_mid_loop = False
                if demand_models and settings["auto_redeem_reset"]:
                    for idx, model_name in enumerate(demand_models):
                        if _unloaded.is_set():
                            remaining = demand_models[idx:]
                            with SHARED_RUNTIME.state_lock:
                                _queue_pending_refresh(
                                    pending_refreshes,
                                    home,
                                    limited_models=remaining,
                                    owner_token=refresh_owners.get(home, _MODULE_TOKEN),
                                    dispatch_fn=refresh_dispatches.get(home, _schedule_refresh),
                                )
                            interrupted_mid_loop = True
                            break
                        try:
                            maybe_redeem_reset(model_name)
                        except Exception:
                            logger.warning("Codex auto-redeem reset failed for %s", model_name, exc_info=True)
                if interrupted_mid_loop or _unloaded.is_set():
                    break

                should_overview = not (
                    pass_from_api
                    and not pass_opening
                    and not pass_full_pool
                    and not demand_models
                    and not refreshed.get("updated")
                    and not refreshed.get("benches_changed")
                    and not refreshed.get("errors")
                )
                if should_overview:
                    try:
                        get_pool_overview()
                    except Exception:
                        logger.warning("Codex background pool overview failed", exc_info=True)

                with SHARED_RUNTIME.state_lock:
                    if _unloaded.is_set() or get_hermes_home() != home or refresh_owners.get(home) is not _MODULE_TOKEN:
                        break
                    current_pass = _pop_next_pass(pending_refreshes, home)
        except Exception:
            logger.warning("Codex background quota check failed", exc_info=True)
        finally:
            handoff_dispatch = None
            with SHARED_RUNTIME.state_lock:
                SHARED_RUNTIME.workers.discard(home)
                if worker_owners.get(home) is _MODULE_TOKEN:
                    worker_owners.pop(home, None)
                current_owner = refresh_owners.get(home)
                if get_hermes_home() != home:
                    if current_owner is _MODULE_TOKEN:
                        pending_refreshes.pop(home, None)
                elif current_owner is None:
                    pass
                elif current_owner is _MODULE_TOKEN:
                    if not _unloaded.is_set() and not requeued_failed_pass and home in pending_refreshes:
                        handoff_dispatch = _schedule_refresh
                else:
                    if home in pending_refreshes:
                        candidate = refresh_dispatches.get(home)
                        if callable(candidate):
                            handoff_dispatch = candidate
            if handoff_dispatch is not None:
                handoff_dispatch(_drain_only=True)

    worker = threading.Thread(target=copy_context().run, args=(run,), daemon=True, name="codex-quota-refresh")
    try:
        worker.start()
    except RuntimeError:
        with SHARED_RUNTIME.state_lock:
            SHARED_RUNTIME.workers.discard(home)
            if worker_owners.get(home) is _MODULE_TOKEN:
                worker_owners.pop(home, None)
            _queue_pending_refresh(
                pending_refreshes,
                home,
                opening=bool(initial_pass["opening"]),
                full_pool=bool(initial_pass["full_pool"]),
                limited_models=initial_pass["incoming_limits"],
                from_api_call=bool(initial_pass["from_api_call"]),
                provider=initial_pass["provider"],
                owner_token=refresh_owners.get(home, _MODULE_TOKEN),
                dispatch_fn=refresh_dispatches.get(home, _schedule_refresh),
            )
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
    refresh_owners, refresh_dispatches, _, _, legacy_waiters = _runtime_maps()
    with SHARED_RUNTIME.state_lock:
        for home in tuple(owned_homes):
            if refresh_owners.get(home) is _MODULE_TOKEN:
                refresh_owners.pop(home, None)
                if refresh_dispatches.get(home) is _schedule_refresh:
                    refresh_dispatches.pop(home, None)
                legacy_waiters.discard(home)
        owned_homes.clear()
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
    _schedule_refresh(_drain_only=True)
