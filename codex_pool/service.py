"""Single-source pool operations, quota caching, banked-reset redemption, parking, and strategy management over `credential_pool['openai-codex']`."""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
import sys
import time
import uuid
from dataclasses import dataclass, replace
from typing import Any

from httpx import HTTPStatusError

from agent.account_usage import fetch_account_usage, redeem_codex_reset_credit
from agent.credential_pool import (
    AUTH_TYPE_OAUTH,
    STATUS_DEAD,
    STATUS_EXHAUSTED,
    STRATEGY_FILL_FIRST,
    SUPPORTED_POOL_STRATEGIES,
    PooledCredential,
    get_pool_strategy,
    model_cooldown_until,
    load_pool,
)
from hermes_cli.config import load_config, save_config
from hermes_cli.plugin_events import broadcast_plugin_event
from plugins.plugin_storage import plugin_data_dir
from utils import atomic_json_write

from . import CODEX_DEFAULT_BASE_URL, CODEX_PROVIDER_ID, PLUGIN_ID, PLUGIN_VERSION, SHARED_RUNTIME
from . import auto_ping
from .availability import (
    PARKED_REASON, QUOTA_AUTH_ERROR, PoolConflict, PoolSaveError, _drop_runtime, _hold_runtime, account_status,  # noqa: F401
    borrowed_pool_root, classify_runtime_cooldown, clear_held_quota_runtime, clear_runtime_pause, has_auth_episode,
    inspect_quota, is_empty_refresh_bench, is_quota_pause, is_reserve_pause, locked_pool, matches_own_refresh_bench,
    model_limits, normalize_quota_cache, reconcile_pauses, reserve_policy, runtime_deadline, save_pool_changes,
    secret_fingerprint, timestamp, try_profile_lock, valid_percent,
)
from .jwt_meta import (
    build_seat_provider_id,
    extract_account_identity,
    normalize_nfc,
    resolve_display_label,
    truncate_codepoints,
)

logger = logging.getLogger(__name__)

_STATE_LOCK = SHARED_RUNTIME.state_lock
_ROOT = Path(__file__).parents[1]
_BACKEND_FILES = (*Path(__file__).parent.glob("*.py"), _ROOT / "__init__.py", _ROOT / "dashboard" / "plugin_api.py", _ROOT / "plugin.yaml")
_LOADED_STAMPS = {p: p.stat().st_mtime_ns for p in _BACKEND_FILES}
SUPPORTED_UI_LANGUAGES = frozenset({"auto", "vi", "en"})
DEFAULT_CODEX_FALLBACK_MODEL = "gpt-6-sol"
DEFAULT_SETTINGS: dict[str, Any] = {
    "expose_account_providers": True,
    "auto_promote_least_used": False,
    "auto_redeem_reset": False,
    "quota_refresh_minutes": 5,
    "ui_language": "auto",
    "reserve_5h_enabled": False,
    "reserve_5h_pct": 10,
    "reserve_7d_enabled": False,
    "reserve_7d_pct": 10,
}
_RESERVE_TOGGLE_KEYS = ("reserve_5h_enabled", "reserve_7d_enabled")
_RESERVE_PCT_KEYS = ("reserve_5h_pct", "reserve_7d_pct")
_RESERVE_KEYS = _RESERVE_TOGGLE_KEYS + _RESERVE_PCT_KEYS


def _state_file_path():
    return plugin_data_dir(PLUGIN_ID) / "state.json"


def _clean_cached_quota(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"last_error": "Invalid quota record"}
    data = dict(raw)
    invalid = False
    now = time.time()
    for key in ("fetched_at", "started_at", "last_attempt_at", "invalidated_at", "auth_failed_at", "auth_bench_at"):
        if key in data:
            value = timestamp(data[key])
            # Usage snapshots round to datetime microseconds. Other fields come from time.time().
            if key == "fetched_at" and value and value > now and value == round(now, 6):
                value = now
            if value is None or value > now:
                data.pop(key)
                invalid = True
            else:
                data[key] = value
    for window in ("session", "weekly"):
        percent = f"{window}_used_pct"
        reset = f"{window}_reset_at"
        if data.get(percent) is not None and not valid_percent(data[percent]):
            data.pop(percent)
            invalid = True
        if data.get(reset) is not None and timestamp(data[reset]) is None:
            data.pop(reset)
            invalid = True
    credits = data.get("banked_resets", 0)
    if type(credits) is not int or credits < 0:
        data["banked_resets"] = 0
        invalid = True
    details = data.get("details", [])
    if not isinstance(details, list) or not all(isinstance(line, str) for line in details):
        data.pop("details")
        invalid = True
    extras = data.get("extra_windows", [])
    if not isinstance(extras, list) or not all(
        isinstance(item, dict)
        and item.keys() <= {"label", "scope", "used_percent", "reset_at"}
        and isinstance(item.get("label"), str)
        and isinstance(item.get("scope", ""), str)
        and valid_percent(item.get("used_percent"))
        and (item.get("reset_at") is None or timestamp(item["reset_at"]))
        for item in extras
    ):
        data.pop("extra_windows")
        invalid = True
    windows = data.get("reset_windows", {})
    if not isinstance(windows, dict) or not all(
        name in ("session", "weekly") and (deadline is None or timestamp(deadline))
        for name, deadline in windows.items()
    ):
        data.pop("reset_windows")
        invalid = True
    if not isinstance(data.get("plan", ""), str):
        data.pop("plan")
        invalid = True
    for key in ("principal", "auth_token_fp", "auth_refresh_fp"):
        if key in data and (not isinstance(data[key], str) or not data[key]):
            data.pop(key)
            invalid = True
    if "recheck_required" in data and not isinstance(data["recheck_required"], bool):
        data.pop("recheck_required")
        invalid = True
    if invalid or (data.get("last_error") is not None and not isinstance(data["last_error"], str)):
        data["last_error"] = "Invalid quota record"
    return data


class StateUnavailable(OSError):
    def __init__(self):
        super().__init__("Cannot read plugin state.json. Check file access and JSON contents, then retry.")


def _read_receipt(raw: Any) -> dict:
    if raw == {}:
        return {}
    if isinstance(raw, dict) and isinstance(raw.get("id"), str) and raw["id"]:
        at = timestamp(raw.get("at"))
        until = timestamp(raw.get("until"))
        if at and until and raw.get("status") in ("preparing", "pending", "reset", "unknown"):
            return {**raw, "at": at, "until": until}
    raise StateUnavailable()


def _preparation_only(receipt):
    attempt = receipt.get("attempt")
    return (
        receipt.get("status") == "preparing" and isinstance(attempt, str)
        and len(attempt) == 32 and all(ch in "0123456789abcdef" for ch in attempt)
    )


def _pre_reset_observation(current: dict, data: dict) -> bool:
    cutoff = current.get("invalidated_at")
    if not cutoff:
        return False
    if data["fetched_at"] <= cutoff:
        return True
    previous = current.get("reset_windows") or {}
    for name in ("session", "weekly"):
        if data.get(f"{name}_used_pct") != 100:
            continue
        old_deadline = timestamp(previous.get(name))
        if not old_deadline:
            if not current.get("fetched_at") and time.time() < cutoff + 60:
                return True
            continue
        new_deadline = timestamp(data.get(f"{name}_reset_at"))
        if new_deadline and new_deadline > old_deadline + 1:
            continue
        # A replenished window can fill again without its deadline changing.
        confirmed = timestamp(current.get(f"{name}_reset_at"))
        if not confirmed or not new_deadline or abs(confirmed - new_deadline) > 1:
            return True
        if data["banked_resets"] > current.get("banked_resets", 0):
            return True
    return False


def _read_state_file() -> dict:
    try:
        path = _state_file_path()
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            # A dangling link or a failed open on an existing file is not a new profile.
            try:
                path.lstat()
            except FileNotFoundError:
                return {}
            raise
    except (OSError, ValueError, RecursionError) as exc:
        raise StateUnavailable() from exc
    if not isinstance(data, dict):
        raise StateUnavailable()
    return data


def _clean_runtime_until(raw: Any) -> dict[str, float]:
    if not isinstance(raw, dict):
        raise StateUnavailable()
    cleaned: dict[str, float] = {}
    for entry_id, value in raw.items():
        if not isinstance(entry_id, str) or not entry_id:
            raise StateUnavailable()
        when = timestamp(value)
        if when is None:
            raise StateUnavailable()
        cleaned[entry_id] = when
    return cleaned


def _clean_runtime_meta(raw: Any, runtime_until: dict[str, float]) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        raise StateUnavailable()
    cleaned: dict[str, dict[str, Any]] = {}
    for entry_id, meta in raw.items():
        if not isinstance(entry_id, str) or not entry_id or not isinstance(meta, dict):
            raise StateUnavailable()
        until = timestamp(meta.get("until"))
        if until is None:
            raise StateUnavailable()
        if "principal" in meta and meta["principal"] is not None and (not isinstance(meta["principal"], str) or not meta["principal"]):
            raise StateUnavailable()
        if "code" in meta and meta["code"] is not None and (type(meta["code"]) is not int or not (100 <= meta["code"] <= 599)):
            raise StateUnavailable()
        for text_key in ("reason", "message", "failure_reason", "cooldown_kind"):
            if text_key in meta and meta[text_key] is not None and not isinstance(meta[text_key], str):
                raise StateUnavailable()
        if "transient_strikes" in meta and meta["transient_strikes"] is not None:
            if type(meta["transient_strikes"]) is not int or meta["transient_strikes"] < 0:
                raise StateUnavailable()
        normalized = dict(meta)
        normalized["until"] = until
        for ts_key in ("transient_at", "cleared_at"):
            if ts_key in meta and meta[ts_key] is not None:
                ts = timestamp(meta[ts_key])
                if ts is None:
                    raise StateUnavailable()
                normalized[ts_key] = ts
        held_until = runtime_until.get(entry_id)
        if held_until is None or abs(until - held_until) > 1e-6:
            # Drop orphan or mismatched provenance so legacy numeric runtime_until falls back conservatively.
            continue
        cleaned[entry_id] = normalized
    return cleaned


def load_plugin_state() -> dict[str, Any]:
    with _STATE_LOCK:
        data = _read_state_file()
        for key in ("quota_cache", "runtime_until", "runtime_meta", "observed", "label_overrides", "seat_slugs", "auto_ping"):
            if not isinstance(data.setdefault(key, {}), dict):
                raise StateUnavailable()
        for key in ("registered_seat_ids", "retired_seat_ids", "parked_ids"):
            values = data.setdefault(key, [])
            if not isinstance(values, list) or any(not isinstance(item, str) or not item for item in values):
                raise StateUnavailable()
        for key in ("label_overrides", "seat_slugs"):
            if any(not isinstance(value, str) for value in data[key].values()):
                raise StateUnavailable()
        if not isinstance(data.setdefault("history", []), list) or not isinstance(data.setdefault("pings_paused", False), bool):
            raise StateUnavailable()
        if len(auto_ping.read_configs(data["auto_ping"])) != len(data["auto_ping"]):
            raise StateUnavailable()
        runtime_until = _clean_runtime_until(data["runtime_until"])
        return {
            **data,
            "quota_cache": {k: _clean_cached_quota(v) for k, v in data["quota_cache"].items()},
            "runtime_until": runtime_until,
            "runtime_meta": _clean_runtime_meta(data["runtime_meta"], runtime_until),
            "history": [
                {
                    "at": when, "slot": e["slot"], "kind": e["kind"],
                    **({"from_slot": e["from_slot"]} if type(e.get("from_slot")) is int and e["from_slot"] > 0 else {}),
                }
                for e in data["history"]
                if isinstance(e, dict) and (when := timestamp(e.get("at"))) and type(e.get("slot")) is int and isinstance(e.get("kind"), str)
            ][:50],
            "observed": dict(data.get("observed") or {}),
            "preferred": data.get("preferred"),
            "redemption": _read_receipt(data.get("redemption", {})),
        }


def save_plugin_state(state: dict[str, Any]) -> None:
    with _STATE_LOCK:
        atomic_json_write(_state_file_path(), state)


def _enabled(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "on", "yes"}
    return value is True or (type(value) is int and value == 1)


def _config_for_display():
    try:
        return load_config() or {}
    except Exception:
        return {}


def _read_config_strict() -> tuple[dict[str, Any], bool]:
    try:
        cfg = load_config()
    except Exception as exc:
        logger.warning("Could not load Hermes config for reserve policy (%s); preserving active reserve pauses", type(exc).__name__)
        return {}, True
    if cfg is not None and (not isinstance(cfg, dict) or getattr(cfg, "read_error", None) is not None):
        logger.warning("Unexpected or unreadable Hermes config (%s); preserving active reserve pauses", type(cfg).__name__)
        return {}, True
    return (cfg or {}), False


def _read_reserve_policy_strict() -> tuple[dict[str, int | None], bool]:
    cfg, config_error = _read_config_strict()
    if config_error:
        return {"session": None, "weekly": None}, True
    return reserve_policy(_plugin_settings(cfg)), False


def read_plugin_settings() -> dict[str, Any]:
    return _plugin_settings(_config_for_display())


def _plugin_settings(cfg):
    entries = (cfg.get("plugins") or {}).get("entries") or {}
    plugin_entry = entries.get(PLUGIN_ID) if isinstance(entries, dict) else None
    raw_settings = plugin_entry.get("settings") if isinstance(plugin_entry, dict) else None
    settings = dict(DEFAULT_SETTINGS)
    if isinstance(raw_settings, dict):
        if "expose_account_providers" in raw_settings:
            settings["expose_account_providers"] = _enabled(raw_settings["expose_account_providers"])
        settings["auto_redeem_reset"] = raw_settings.get("auto_redeem_reset") is True
        if "auto_promote_least_used" in raw_settings:
            settings["auto_promote_least_used"] = _enabled(raw_settings["auto_promote_least_used"])
        if "quota_refresh_minutes" in raw_settings:
            try:
                minutes = int(raw_settings["quota_refresh_minutes"])
                settings["quota_refresh_minutes"] = max(1, min(minutes, 120))
            except (TypeError, ValueError):
                pass
        if "ui_language" in raw_settings:
            lang = str(raw_settings.get("ui_language") or "").strip().lower()
            if lang in SUPPORTED_UI_LANGUAGES:
                settings["ui_language"] = lang
        for key in _RESERVE_TOGGLE_KEYS:
            if key in raw_settings and type(raw_settings[key]) is bool:
                settings[key] = raw_settings[key]
        for key in _RESERVE_PCT_KEYS:
            value = raw_settings.get(key)
            if type(value) is int and 1 <= value <= 99:
                settings[key] = value
    return settings


def _validate_reserve_updates(updates: dict[str, Any]) -> str | None:
    for key in _RESERVE_TOGGLE_KEYS:
        if key in updates and type(updates[key]) is not bool:
            return f"{key} must be a boolean."
    for key in _RESERVE_PCT_KEYS:
        if key in updates:
            value = updates[key]
            if type(value) is not int or not (1 <= value <= 99):
                return f"{key} must be an integer between 1 and 99."
    return None


def update_plugin_settings(updates: dict[str, Any]) -> dict[str, Any]:
    if reserve_error := _validate_reserve_updates(updates):
        return {"ok": False, "error": reserve_error}
    has_reserve_update = any(key in updates for key in _RESERVE_KEYS)
    with locked_pool():
        cfg = load_config()
        state = load_plugin_state() if has_reserve_update else None
        # Convert to a plain dict so rolling back an EmptyConfigRead is never blocked by _refuse_empty_read_overwrite.
        previous_cfg = {k: copy.deepcopy(v) for k, v in cfg.items()} if isinstance(cfg, dict) else {}
        plugins_block = cfg.setdefault("plugins", {})
        if not isinstance(plugins_block, dict):
            plugins_block = {}
            cfg["plugins"] = plugins_block
        entries_block = plugins_block.setdefault("entries", {})
        if not isinstance(entries_block, dict):
            entries_block = {}
            plugins_block["entries"] = entries_block
        plugin_block = entries_block.setdefault(PLUGIN_ID, {})
        if not isinstance(plugin_block, dict):
            plugin_block = {}
            entries_block[PLUGIN_ID] = plugin_block
        settings_block = plugin_block.setdefault("settings", {})
        if not isinstance(settings_block, dict):
            settings_block = {}
            plugin_block["settings"] = settings_block

        if "expose_account_providers" in updates and updates["expose_account_providers"] is not None:
            settings_block["expose_account_providers"] = _enabled(updates["expose_account_providers"])
        if "auto_redeem_reset" in updates:
            settings_block["auto_redeem_reset"] = updates["auto_redeem_reset"] is True
        if "auto_promote_least_used" in updates and updates["auto_promote_least_used"] is not None:
            settings_block["auto_promote_least_used"] = _enabled(updates["auto_promote_least_used"])
        if "quota_refresh_minutes" in updates and updates["quota_refresh_minutes"] is not None:
            try:
                minutes = max(1, min(int(updates["quota_refresh_minutes"]), 120))
                settings_block["quota_refresh_minutes"] = minutes
            except (TypeError, ValueError):
                return {"ok": False, "error": "quota_refresh_minutes must be an integer between 1 and 120."}
        if "ui_language" in updates and updates["ui_language"] is not None:
            lang = str(updates["ui_language"]).strip().lower()
            if lang not in SUPPORTED_UI_LANGUAGES:
                allowed = ", ".join(sorted(SUPPORTED_UI_LANGUAGES))
                return {"ok": False, "error": f"ui_language must be one of: {allowed}."}
            settings_block["ui_language"] = lang
        for key in _RESERVE_KEYS:
            if key in updates:
                settings_block[key] = updates[key]

        save_config(cfg)
        if has_reserve_update and state is not None:
            reserve = reserve_policy(_plugin_settings(cfg))
            try:
                entries = load_pool(CODEX_PROVIDER_ID).entries()
                paused_changed = reconcile_pauses(state, entries, reserve=reserve, persist_state=save_plugin_state)
                ping_changed = auto_ping.on_settings_change(state, entries, reserve)
                if paused_changed or ping_changed:
                    save_plugin_state(state)
            except Exception:
                try:
                    save_config(previous_cfg)
                except Exception:
                    logger.warning("Could not roll back config.yaml after reserve reconciliation error", exc_info=True)
                raise
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("settings")
    return {"ok": True, "data": read_plugin_settings()}


def set_pool_strategy(strategy: str) -> dict[str, Any]:
    clean = str(strategy or "").strip().lower()
    if clean not in SUPPORTED_POOL_STRATEGIES:
        allowed = ", ".join(sorted(SUPPORTED_POOL_STRATEGIES))
        return {"ok": False, "error": f"Unsupported strategy '{strategy}'. Expected one of: {allowed}."}
    with locked_pool():
        cfg = load_config()
        strategies = cfg.setdefault("credential_pool_strategies", {})
        if not isinstance(strategies, dict):
            strategies = {}
            cfg["credential_pool_strategies"] = strategies
        strategies[CODEX_PROVIDER_ID] = clean
        save_config(cfg)
    notify_state_updated("strategy")
    return {"ok": True, "data": {"strategy": clean}}


def is_entry_parked(entry: PooledCredential, parked_ids: set[str] | None = None) -> bool:
    if (entry.last_error_reason or "") == PARKED_REASON:
        return True
    if parked_ids is None:
        parked_ids = set(load_plugin_state().get("parked_ids") or [])
    return entry.id in parked_ids


def _ensure_seat_map(entries: list[PooledCredential], state: dict[str, Any]) -> tuple[dict[str, str], bool]:
    previous = state["seat_slugs"]
    retired = set(state["retired_seat_ids"])
    retired.update(set(state["registered_seat_ids"]) - set(previous.values()))
    active = {entry.id for entry in entries}
    removed = set(previous) | set(state["parked_ids"])
    account_fields = ("label_overrides", "quota_cache", "runtime_until", "runtime_meta", "observed", "auto_ping")
    for field in account_fields:
        removed.update(state[field])
    removed.difference_update(active)
    if removed:
        retired.update(previous[key] for key in removed if key in previous)
        state["parked_ids"] = sorted(set(state["parked_ids"]) - removed)
        for key in removed:
            for field in account_fields:
                state[field].pop(key, None)
    assigned = {}
    reserved = set(retired)
    for key, slug in previous.items():
        if key in active and slug not in reserved:
            assigned[key] = slug
            reserved.add(slug)
    for idx, entry in enumerate(entries, start=1):
        if entry.id in assigned:
            continue
        label = resolve_display_label(
            entry.label, state["label_overrides"].get(entry.id), extract_account_identity(entry.access_token), fallback_index=idx,
        )
        assigned[entry.id] = build_seat_provider_id(label, entry.id, reserved)
    registered = sorted(assigned.values())
    obsolete = sorted(retired)
    changed = bool(removed) or previous != assigned or state["registered_seat_ids"] != registered or state["retired_seat_ids"] != obsolete
    state.update(seat_slugs=assigned, registered_seat_ids=registered, retired_seat_ids=obsolete)
    return assigned, auto_ping.prune(entries, state) or changed


def _extract_banked_resets(raw_payload: Any) -> int:
    if not isinstance(raw_payload, dict):
        return 0
    credits_block = raw_payload.get("rate_limit_reset_credits")
    if not isinstance(credits_block, dict):
        return 0
    count = credits_block.get("available_count")
    if count is None:
        return 0
    if type(count) is not int or count < 0:
        raise ValueError("Invalid reset count")
    return count


def _clean_usage_details(details: Any) -> list[str]:
    out: list[str] = []
    for item in details or ():
        line = str(item or "").strip()
        if not line:
            continue
        lower = line.lower()
        if "banked" in lower and "/usage reset" in lower:
            continue
        out.append(line)
    return out


def _reconcile_after_token_refresh() -> None:
    try:
        with locked_pool():
            state = load_plugin_state()
            reserve, reserve_unknown = _read_reserve_policy_strict()
            if reconcile_pauses(state, persist_state=save_plugin_state, reserve=reserve, preserve_existing_reserve=reserve_unknown):
                save_plugin_state(state)
    except (StateUnavailable, PoolConflict, PoolSaveError, OSError) as exc:
        logger.warning("Could not reconcile pool pauses after token refresh (%s)", type(exc).__name__)


def _prepare_entry_token(pool: Any, entry: PooledCredential) -> tuple[PooledCredential, str]:
    token = (entry.runtime_api_key or entry.access_token or "").strip()
    if not token:
        return entry, ""
    if extract_account_identity(token).is_expiring(90):
        try:
            refreshed = pool.try_refresh_matching(credential_id=entry.id)
            if refreshed is not None:
                next_tok = (refreshed.runtime_api_key or refreshed.access_token or "").strip()
                if next_tok:
                    _reconcile_after_token_refresh()
                    return refreshed, next_tok
        except Exception:
            logger.debug("Pre-usage token refresh failed for %s", entry.id, exc_info=True)
    return entry, token


def _renew_quota_credential(entry: PooledCredential) -> tuple[PooledCredential | None, bool, float | None]:
    """Only refresh an owned Codex grant once per continuous 401, under quota-renewal.lock."""
    if borrowed_pool_root(CODEX_PROVIDER_ID) is not None:
        return None, False, None
    if (entry.runtime_base_url or CODEX_DEFAULT_BASE_URL).rstrip("/") != CODEX_DEFAULT_BASE_URL:
        return None, False, None
    identity = extract_account_identity(entry.runtime_api_key)
    if entry.auth_type != AUTH_TYPE_OAUTH or not identity.chatgpt_account_id or not identity.subject:
        return None, False, None

    state = load_plugin_state()
    pool = load_pool(CODEX_PROVIDER_ID)
    entries = pool.entries()
    live = next((row for row in entries if row.id == entry.id), None)
    if live is None or live.last_status == STATUS_DEAD or is_entry_parked(live, set(state["parked_ids"])):
        return None, False, None
    if live.runtime_base_url != entry.runtime_base_url or live.auth_type != entry.auth_type:
        return None, False, None
    if live.runtime_api_key != entry.runtime_api_key:
        if not live.runtime_api_key or extract_account_identity(live.runtime_api_key).principal_key != identity.principal_key:
            return None, False, None
        latest_cached, _, _ = normalize_quota_cache(live, state["quota_cache"].get(entry.id))
        if latest_cached.get("auth_token_fp") == secret_fingerprint(live.runtime_api_key):
            return None, False, None
        return live, False, None

    latest_cached, _, _ = normalize_quota_cache(live, state["quota_cache"].get(entry.id))
    if not live.refresh_token or live.refresh_token != entry.refresh_token:
        return None, False, None
    if has_auth_episode(latest_cached):
        recorded_refresh = latest_cached.get("auth_refresh_fp")
        if recorded_refresh and recorded_refresh == secret_fingerprint(live.refresh_token):
            return None, False, None
        if not latest_cached.get("auth_token_fp"):
            return None, False, None
    now = time.time()
    sole = sum(row.last_status != STATUS_DEAD for row in entries) <= 1
    own_bench = matches_own_refresh_bench(live, latest_cached)
    if (not own_bench and (runtime_deadline(live, sole) or 0) > now) or state["runtime_until"].get(entry.id, 0) > now:
        return None, False, None

    before_live = live
    try:
        refreshed = pool.try_refresh_matching(api_key_hint=entry.runtime_api_key, credential_id=entry.id)
    except Exception as exc:
        logger.debug("Codex quota credential renewal failed (%s)", type(exc).__name__)
        refreshed = None
    if refreshed is None:
        after_live = next((row for row in load_pool(CODEX_PROVIDER_ID).entries() if row.id == entry.id), None)
        bench_at = None
        if (
            after_live is not None
            and (after_live.access_token, after_live.refresh_token) == (before_live.access_token, before_live.refresh_token)
            and is_empty_refresh_bench(after_live)
            and (
                after_live.last_status_at != before_live.last_status_at
                or before_live.last_status != STATUS_EXHAUSTED
                or not is_empty_refresh_bench(before_live)
            )
        ):
            bench_at = after_live.last_status_at
        return None, True, bench_at
    if refreshed.id != entry.id or not refreshed.runtime_api_key or refreshed.runtime_api_key == entry.runtime_api_key:
        return None, True, None
    if extract_account_identity(refreshed.runtime_api_key).principal_key != identity.principal_key:
        return None, True, None
    return refreshed, True, None


def _fetch_single_entry_quota(entry: PooledCredential) -> dict:
    token = (entry.runtime_api_key or "").strip()
    if not token:
        return {"ok": False, "error": "Missing access token"}
    identity = extract_account_identity(token)
    identity_id = f"codex:{identity.principal_key}" if identity.principal_key else None
    unauthorized = False

    def on_error(exc):
        nonlocal unauthorized
        unauthorized = isinstance(exc, HTTPStatusError) and exc.response.status_code == 401

    snapshot = fetch_account_usage(
        CODEX_PROVIDER_ID, base_url=entry.runtime_base_url or CODEX_DEFAULT_BASE_URL,
        api_key=token, read_only=True, identity_id=identity_id, on_error=on_error,
    )
    if unauthorized:
        return {"ok": False, "error": QUOTA_AUTH_ERROR}
    if snapshot is None or snapshot.unavailable_reason or not snapshot.windows:
        return {"ok": False, "error": "Usage snapshot unavailable"}
    if snapshot.identity and identity_id and snapshot.identity != identity_id:
        return {"ok": False, "error": "Usage identity changed"}
    usage = {}
    extra_windows = []
    for window in snapshot.windows:
        key = (window.label or "").strip().lower()
        used = window.used_percent
        reset = window.reset_at.isoformat() if window.reset_at else None
        if not valid_percent(used):
            continue
        if key in {"session", "weekly"} and window.scope == "account":
            usage[f"{key}_used_pct"] = used
            usage[f"{key}_reset_at"] = reset
        else:
            extra_windows.append({"label": window.label, "used_percent": used, "reset_at": reset, "scope": window.scope})
    if not usage:
        return {"ok": False, "error": "Usage windows unavailable"}
    limits = snapshot.raw.get("rate_limit") if isinstance(snapshot.raw, dict) else None
    if isinstance(limits, dict):
        durations = [
            window.get("limit_window_seconds") for name in ("primary_window", "secondary_window")
            if isinstance(window := limits.get(name), dict)
        ]
        single_window = len(durations) == 1 and any(limits.get(name, {}) is None for name in ("primary_window", "secondary_window"))
        for name, seconds, other in (("session", auto_ping.WINDOW, 604800), ("weekly", 604800, auto_ping.WINDOW)):
            if durations.count(seconds) == 1:
                usage[f"{name}_applicable"] = True
            elif single_window and other in durations and f"{name}_used_pct" not in usage:
                usage[f"{name}_applicable"] = False
    data = {
        **usage,
        "fetched_at": snapshot.fetched_at.timestamp(),
        "plan": snapshot.plan or "",
        "banked_resets": _extract_banked_resets(snapshot.raw),
        "details": _clean_usage_details(snapshot.details),
        "extra_windows": extra_windows,
    }
    return {"ok": True, "data": data}


def _read_current_main_model(cfg: dict[str, Any]) -> tuple[str, str]:
    model_block = cfg.get("model")
    if isinstance(model_block, str):
        return "", model_block.strip()
    if not isinstance(model_block, dict):
        return "", ""
    default_val = model_block.get("default")
    if not default_val:
        default_val = model_block.get("model")
    if isinstance(default_val, dict):
        prov = str(default_val.get("provider") or model_block.get("provider") or "")
        mod = str(default_val.get("model") or default_val.get("default") or "")
    else:
        prov = str(model_block.get("provider") or "")
        mod = str(default_val or "")
    return prov.strip().lower(), mod.strip()


def _recommended_codex_model(candidate_models: list[str]) -> str:
    return candidate_models[0] if candidate_models else DEFAULT_CODEX_FALLBACK_MODEL


def _build_chat_model_status(accounts: list[dict[str, Any]], retired: list[str], cfg, catalog) -> dict[str, Any]:
    cur_provider, cur_model = _read_current_main_model(cfg)
    active_seat_to_label = {
        str(acc["virtual_provider_id"]): str(acc["label"])
        for acc in accounts
        if acc.get("virtual_provider_id")
    }
    all_seat_to_label = {
        str(acc["assigned_seat_id"]): str(acc["label"])
        for acc in accounts
        if acc.get("assigned_seat_id")
    }
    using_pool = cur_provider == CODEX_PROVIDER_ID
    using_seat = cur_provider in all_seat_to_label or cur_provider in retired
    seat_paused = bool(using_seat and cur_provider not in active_seat_to_label)
    candidate_models, source = catalog
    recommended = _recommended_codex_model(candidate_models)
    return {
        "provider": cur_provider or "auto",
        "model": cur_model,
        "using_codex_pool": using_pool,
        "using_codex_seat": using_seat,
        "using_any_codex": bool(using_pool or (using_seat and not seat_paused)),
        "seat_paused": seat_paused,
        "pinned_account_label": all_seat_to_label.get(cur_provider),
        "recommended_model": cur_model if ((using_pool or using_seat) and cur_model) else recommended,
        "available_models": candidate_models[:40],
        "catalog_source": source,
    }


def _commit_refresh_result(
    entry: PooledCredential,
    result: dict,
    *,
    started: float,
    owner: Path | None,
    state_path: Path,
    previous: dict,
    attempted_refresh: bool,
    bench_at: float | None,
) -> tuple[str, str | None]:
    if state_path != _state_file_path() or borrowed_pool_root(CODEX_PROVIDER_ID) != owner:
        return "skipped", None
    with locked_pool():
        latest = load_plugin_state()
        cache = latest["quota_cache"]
        current = cache.get(entry.id, {})
        live = next((e for e in load_pool(CODEX_PROVIDER_ID).entries() if e.id == entry.id), None)
        if live is None or live.access_token != entry.access_token or is_entry_parked(live, set(latest["parked_ids"])):
            return "skipped", None
        if live.last_status == STATUS_DEAD and result.get("error") != QUOTA_AUTH_ERROR:
            return "skipped", None
        if max(current.get("started_at", 0), current.get("invalidated_at", 0)) > started:
            return "skipped", None
        if current != previous and current.get("started_at", 0) >= started:
            return "skipped", None
        effective_current, _, _ = normalize_quota_cache(live, current)
        reserve, reserve_unknown = _read_reserve_policy_strict()
        error = result.get("error")
        if result["ok"]:
            data = result["data"]
            if data["fetched_at"] < (effective_current.get("fetched_at") or 0):
                return "skipped", None
            for name in ("weekly", "session"):
                field = f"{name}_used_pct"
                if field in data or data.get(f"{name}_applicable") is False:
                    continue
                prev_used = effective_current.get(field)
                if not valid_percent(prev_used):
                    continue
                floor = reserve.get(name)
                prev_reserved = (
                    type(floor) is int
                    and 1 <= floor <= 99
                    and effective_current.get(f"{name}_applicable") is not False
                    and float(prev_used) >= (100 - floor)
                )
                if prev_used >= 100 or prev_reserved or (reserve_unknown and is_reserve_pause(live)):
                    info = inspect_quota(effective_current, time.time(), entry=live, reserve=reserve)
                    if not info[f"{name}_reset_passed"]:
                        error = "Waiting for a complete quota update"
            if _pre_reset_observation(effective_current, data):
                error = "Waiting for reset confirmation"
        now = time.time()
        principal = extract_account_identity(live.access_token).principal_key
        if error:
            if error == QUOTA_AUTH_ERROR:
                next_cache = {
                    **effective_current,
                    "last_error": QUOTA_AUTH_ERROR,
                    "last_attempt_at": now,
                    "started_at": started,
                    "auth_failed_at": now,
                }
                access_fp = secret_fingerprint(live.access_token)
                if access_fp:
                    next_cache["auth_token_fp"] = access_fp
                if attempted_refresh:
                    refresh_fp = secret_fingerprint(live.refresh_token)
                    if refresh_fp:
                        next_cache["auth_refresh_fp"] = refresh_fp
                if bench_at is not None:
                    next_cache["auth_bench_at"] = bench_at
                else:
                    next_cache.pop("auth_bench_at", None)
                next_cache.pop("recheck_required", None)
            elif has_auth_episode(effective_current):
                next_cache = {
                    **effective_current,
                    "last_error": QUOTA_AUTH_ERROR,
                    "last_attempt_at": now,
                    "started_at": started,
                }
                if "auth_failed_at" not in next_cache:
                    next_cache["auth_failed_at"] = timestamp(effective_current.get("last_attempt_at")) or now
                access_fp = secret_fingerprint(live.access_token)
                if access_fp and "auth_token_fp" not in next_cache:
                    next_cache["auth_token_fp"] = access_fp
            else:
                next_cache = {**effective_current, "last_error": error, "last_attempt_at": now, "started_at": started}
            if principal:
                next_cache["principal"] = principal
            cache[entry.id] = next_cache
        else:
            if "invalidated_at" in effective_current:
                data["invalidated_at"] = effective_current["invalidated_at"]
                data["reset_windows"] = effective_current.get("reset_windows", {})
            if principal:
                data["principal"] = principal
            cache[entry.id] = {**data, "started_at": started}
            auto_ping.on_usage(latest, live, effective_current, cache[entry.id])
        save_plugin_state(latest)
        return ("error" if error else "updated"), error


def _refresh_one(
    entry: PooledCredential,
    ttl: int,
    force: bool,
    *,
    active_traffic: bool = False,
) -> tuple[str, str | None]:
    key = (_state_file_path(), entry.id)
    with _STATE_LOCK:
        if key in SHARED_RUNTIME.refreshing:
            return "in_progress", None
        SHARED_RUNTIME.refreshing.add(key)
    try:
        state = load_plugin_state()
        if is_entry_parked(entry, set(state["parked_ids"])):
            return "skipped", None
        previous = state["quota_cache"].get(entry.id, {})
        reserve = reserve_policy(read_plugin_settings())
        if not force and not inspect_quota(
            previous, time.time(), ttl, entry=entry, reserve=reserve, active_traffic=active_traffic,
        )["is_stale"]:
            return "skipped", None
        started = time.time()
        owner = borrowed_pool_root(CODEX_PROVIDER_ID)
        attempted_refresh = False
        bench_at: float | None = None
        try:
            result = _fetch_single_entry_quota(entry)
            if result.get("error") == QUOTA_AUTH_ERROR and owner is None and key[0] == _state_file_path():
                with try_profile_lock("quota-renewal.lock") as acquired:
                    if not acquired:
                        return "in_progress", None
                    renewed, attempted_refresh, bench_at = _renew_quota_credential(entry)
                    if renewed is not None:
                        entry = renewed
                        try:
                            result = _fetch_single_entry_quota(entry)
                        except Exception as exc:
                            logger.debug("Codex usage unavailable (%s)", type(exc).__name__)
                            result = {"ok": False, "error": "Usage snapshot unavailable"}
                    return _commit_refresh_result(
                        entry, result, started=started, owner=owner, state_path=key[0],
                        previous=previous, attempted_refresh=attempted_refresh, bench_at=bench_at,
                    )
        except Exception as exc:
            logger.debug("Codex usage unavailable (%s)", type(exc).__name__)
            result = {"ok": False, "error": "Usage snapshot unavailable"}
        return _commit_refresh_result(
            entry, result, started=started, owner=owner, state_path=key[0],
            previous=previous, attempted_refresh=attempted_refresh, bench_at=bench_at,
        )
    finally:
        with _STATE_LOCK:
            SHARED_RUNTIME.refreshing.discard(key)


def refresh_quotas(
    *,
    entry_id: str | None = None,
    force: bool = False,
    active_traffic: bool = False,
    provider: str | None = None,
) -> dict[str, Any]:
    if entry_id is not None and not entry_id.strip():
        return {"ok": False, "error": "account_not_found"}
    targets = {entry_id} if entry_id is not None else None
    fallback_to_all = False
    if targets is None and active_traffic and isinstance(provider, str) and provider.startswith("codex-"):
        seat_targets = {aid for aid, slug in load_plugin_state()["seat_slugs"].items() if slug == provider}
        if seat_targets:
            targets = seat_targets
            fallback_to_all = True
    return _refresh_accounts(
        targets, force=force, reason="quota", active_traffic=active_traffic, fallback_to_all=fallback_to_all,
    )


def _refresh_accounts(
    targets: set[str] | None,
    *,
    force: bool,
    reason: str,
    active_traffic: bool = False,
    fallback_to_all: bool = False,
) -> dict[str, Any]:
    ttl = read_plugin_settings()["quota_refresh_minutes"] * 60
    updated = []
    errors = {}
    in_progress = skipped = 0
    parked = set(load_plugin_state()["parked_ids"])
    entries = load_pool(CODEX_PROVIDER_ID).entries()
    if targets is not None:
        matched = [entry for entry in entries if entry.id in targets]
        if matched:
            entries = matched
        elif not fallback_to_all:
            if reason == "quota":
                return {"ok": False, "error": "account_not_found"}
            entries = []
    for entry in entries:
        if entry.last_status == STATUS_DEAD or is_entry_parked(entry, parked):
            skipped += 1
            continue
        outcome, error = _refresh_one(entry, ttl, force, active_traffic=active_traffic)
        if error:
            errors[entry.id] = error
        elif outcome == "updated":
            updated.append(entry.id)
        elif outcome == "in_progress":
            in_progress += 1
        else:
            skipped += 1
    with locked_pool():
        state = load_plugin_state()
        reserve, reserve_unknown = _read_reserve_policy_strict()
        benches_changed = reconcile_pauses(
            state, persist_state=save_plugin_state, reserve=reserve, preserve_existing_reserve=reserve_unknown,
        )
        if benches_changed:
            save_plugin_state(state)
    if updated or errors or benches_changed or force:
        from .virtual_providers import sync_virtual_providers

        sync_virtual_providers()
        notify_state_updated(reason)
    return {
        "ok": True,
        "data": {
            "updated": len(updated), "updated_ids": updated, "benches_changed": benches_changed,
            "in_progress": in_progress, "skipped": skipped,
            "leader_rotated": False, "errors": errors,
        },
    }


def _record_event(state, kind, slot, *, from_slot=None):
    history = state.setdefault("history", [])
    event = {"at": time.time(), "kind": kind, "slot": slot}
    if from_slot is not None:
        event["from_slot"] = from_slot
    history.insert(0, event)
    del history[50:]


def _record_availability(state, accounts, next_account, strategy):
    previous = state.get("observed") or {}
    current = {a["id"]: a["status"] for a in accounts}
    next_id = next_account["id"] if next_account else None
    if previous == current and state.get("preferred") == next_id:
        return False
    for account in accounts:
        old = previous.get(account["id"])
        if (old and old != account["status"]) or (not old and account["status"] != "ok"):
            _record_event(state, account["status"], account["index"])
    if next_id and state.get("preferred") != next_id and strategy == STRATEGY_FILL_FIRST:
        _record_event(state, "preferred", next_account["index"])
    state["observed"] = current
    state["preferred"] = next_id
    return True


def get_pool_overview(*, refresh_quota: bool = False, force_quota: bool = False) -> dict[str, Any]:
    if refresh_quota:
        refresh_quotas(force=force_quota)

    with locked_pool():
        return _pool_snapshot().overview


@dataclass(frozen=True)
class PoolSnapshot:
    overview: dict[str, Any]
    entries: list[PooledCredential]
    state: dict[str, Any]
    models: list[str]


def _pool_snapshot(*, read_only=False, config=None) -> PoolSnapshot:
    from .virtual_providers import model_catalog

    reserve_unknown = False
    if config is None:
        config, reserve_unknown = _read_config_strict()
    catalog = model_catalog()
    entries = load_pool(CODEX_PROVIDER_ID).entries()
    state = load_plugin_state()
    settings = _plugin_settings(config)
    reserve = reserve_policy(settings)
    changed = not read_only and reconcile_pauses(
        state, entries, persist_state=save_plugin_state, reserve=reserve, preserve_existing_reserve=reserve_unknown,
    )
    if changed:
        entries = load_pool(CODEX_PROVIDER_ID).entries()
    strategy = get_pool_strategy(CODEX_PROVIDER_ID) or STRATEGY_FILL_FIRST
    expose_seats = settings["expose_account_providers"]
    ttl_seconds = settings["quota_refresh_minutes"] * 60
    seat_slugs, seats_changed = _ensure_seat_map(entries, state)
    parked_ids = set(state["parked_ids"])
    overrides = state["label_overrides"]
    quota_cache = state["quota_cache"]
    now = time.time()
    deadlines = []
    accounts: list[dict[str, Any]] = []
    healthy_count = 0
    any_quota_stale = False
    sole_cred = sum(e.last_status != STATUS_DEAD for e in entries) <= 1
    for idx, entry in enumerate(entries):
        identity = extract_account_identity(entry.access_token)
        raw_cached = quota_cache.get(entry.id) if isinstance(quota_cache.get(entry.id), dict) else {}
        cached_q, _, _ = normalize_quota_cache(entry, raw_cached)
        q_info = inspect_quota(cached_q, now, ttl_seconds, entry=entry, reserve=reserve)
        if entry.last_status != STATUS_DEAD and not is_entry_parked(entry, parked_ids):
            deadlines.append(q_info["next_check_at"])
            any_quota_stale |= q_info["is_stale"]
        eff_status, cooldown_remaining, status_detail = account_status(
            entry,
            parked_ids,
            now,
            cached_q=cached_q,
            sole_credential=sole_cred,
            reserve=reserve,
            preserve_existing_reserve=reserve_unknown,
        )
        if eff_status == "ok":
            healthy_count += 1
        display_label = resolve_display_label(
            entry.label,
            overrides.get(entry.id),
            identity,
            fallback_index=idx + 1,
        )
        plan = cached_q.get("plan") or identity.plan_display or ""
        seat_id = seat_slugs.get(entry.id) or ""
        seat_active = bool(expose_seats and eff_status == "ok" and seat_id)
        session_pct = None if q_info["session_reset_passed"] else cached_q.get("session_used_pct")
        weekly_pct = None if q_info["weekly_reset_passed"] else cached_q.get("weekly_used_pct")
        banked_resets = max(0, int(cached_q.get("banked_resets") or 0))
        runtime_info = (
            None
            if (eff_status != "exhausted" or matches_own_refresh_bench(entry, cached_q))
            else classify_runtime_cooldown(entry, now, sole=sole_cred)
        )

        accounts.append({
            "id": entry.id,
            "index": idx + 1,
            "priority": entry.priority,
            "label": display_label,
            "email": identity.email,
            "plan": plan,
            "account_id_short": identity.chatgpt_account_id[:8] if identity.chatgpt_account_id else "",
            "source": entry.source,
            "is_primary_singleton": entry.source == "device_code",
            "can_remove": entry.source != "device_code",
            "status": eff_status,
            "enabled": eff_status != "parked",
            "auto_ping": auto_ping.describe(state, entry, now),
            "model_cooldowns": model_limits(entry, now),
            "status_detail": status_detail,
            "cooldown_remaining_seconds": cooldown_remaining,
            "runtime_cooldown_until": runtime_info[0] if runtime_info else None,
            "runtime_cooldown_provenance": runtime_info[1] if runtime_info else None,
            "last_error_code": None if is_quota_pause(entry) else entry.last_error_code,
            "last_error_reason": (
                None if (eff_status == "parked" or is_quota_pause(entry)) else entry.last_error_reason
            ),
            "last_error_message": (
                None if (eff_status == "parked" or is_quota_pause(entry)) else entry.last_error_message
            ),
            "request_count": entry.request_count,
            "last_refresh": entry.last_refresh,
            "token_expiring": identity.is_expiring(120),
            "virtual_provider_id": seat_id if seat_active else None,
            "assigned_seat_id": seat_id or None,
            "quota": {
                "uncertain": q_info["uncertain"],
                "fetched_at": cached_q.get("fetched_at"),
                "session_applicable": cached_q.get("session_applicable"),
                "weekly_applicable": cached_q.get("weekly_applicable"),
                "session_used_pct": session_pct,
                "session_reset_at": None if q_info["session_reset_passed"] else cached_q.get("session_reset_at"),
                "weekly_used_pct": weekly_pct,
                "weekly_reset_at": None if q_info["weekly_reset_passed"] else cached_q.get("weekly_reset_at"),
                "banked_resets": banked_resets,
                "details": _clean_usage_details(cached_q.get("details")),
                "extra_windows": cached_q.get("extra_windows") or [],
                "last_error": cached_q.get("last_error"),
                "reserved_floor_pct": q_info["reserved_floor_pct"],
                "quota_exhausted": bool(q_info["quota_exhausted"]),
                "quota_reserved": bool(q_info["quota_reserved"]),
            },
        })

    from .oauth_flow import OAUTH_MANAGER

    chat = _build_chat_model_status(accounts, state["retired_seat_ids"], config, catalog)
    model = chat["model"] if chat["using_any_codex"] else chat["recommended_model"]
    for acc in accounts:
        acc["model_blocked"] = any(limit["model"] == model for limit in acc["model_cooldowns"])
        deadlines.extend(limit["until"] for limit in acc["model_cooldowns"])
        if acc["cooldown_remaining_seconds"]:
            deadlines.append(now + acc["cooldown_remaining_seconds"])
        acc["eligible"] = acc["enabled"] and acc["status"] == "ok" and not acc["model_blocked"]
    eligible = [a for a in accounts if a["eligible"]]
    reset_target, reset_blocked = _reset_choice(entries, state, model, now)
    reset_pending = reset_blocked == "reset_pending"
    owner_id = state["redemption"].get("id") if reset_pending else None
    preferred = eligible[0] if eligible and strategy == STRATEGY_FILL_FIRST else None
    history_changed = not read_only and _record_availability(state, accounts, preferred, strategy)
    if history_changed or changed or (seats_changed and not read_only):
        try:
            save_plugin_state(state)
        except OSError:
            if changed or seats_changed:
                raise
            logger.warning("Could not save availability history")
            state["history"] = load_plugin_state()["history"]
    overview = {
        "snapshot_us": time.monotonic_ns() // 1000,
        "history": state["history"],
        "ping_pool": auto_ping.pool_info(state),
        "next_check_at": min(deadlines, default=None),
        "reset_pending": reset_pending,
        "reset_owner_slot": next((a["index"] for a in accounts if a["id"] == owner_id), None),
        "reset_blocked": reset_blocked,
        "reset_target": reset_target,
        "reset_status": state["redemption"].get("status"),
        "diagnostics": {
            "backend_version": PLUGIN_VERSION, "protocol": 10,
            "restart_required": any(not p.exists() or p.stat().st_mtime_ns != stamp for p, stamp in _LOADED_STAMPS.items()),
            "last_quota_at": max((a["quota"]["fetched_at"] or 0 for a in accounts), default=0),
        },
        "provider": CODEX_PROVIDER_ID,
        "strategy": strategy,
        "supported_strategies": sorted(SUPPORTED_POOL_STRATEGIES),
        "settings": settings,
        "quota_stale": any_quota_stale,
        "chat_model": chat,
        "summary": {
            "total": len(accounts),
            "enabled": sum(a["enabled"] for a in accounts),
            "healthy": healthy_count,
            "parked": sum(1 for a in accounts if a["status"] == "parked"),
            "quota_reserved": sum(1 for a in accounts if a["status"] == "quota_reserved"),
            "quota_exhausted": sum(1 for a in accounts if a["status"] == "quota_exhausted"),
            "exhausted": sum(1 for a in accounts if a["status"] == "exhausted"),
            "dead": sum(1 for a in accounts if a["status"] == "dead"),
            "active_account_label": None,
            "model": model,
            "eligible": len(eligible),
            "unknown": sum(1 for a in eligible if a["quota"]["uncertain"]),
            "next_slot": preferred["index"] if preferred else None,
            "next_account_label": preferred["label"] if preferred else None,
        },
        "accounts": accounts,
        "active_oauth_sessions": OAUTH_MANAGER.active_sessions(),
    }
    return PoolSnapshot(overview, entries, state, catalog[0])


@dataclass(frozen=True)
class AccountId:
    value: str


PoolTarget = str | AccountId


def _resolve_pool_target(target: PoolTarget) -> tuple[Any, int | None, PooledCredential | None, str | None]:
    pool = load_pool(CODEX_PROVIDER_ID)
    entries = pool.entries()
    entry_id = target.value if isinstance(target, AccountId) else target
    for idx, entry in enumerate(entries, start=1):
        if entry.id == entry_id:
            return pool, idx, entry, None
    if isinstance(target, AccountId):
        return pool, None, None, "account_not_found"

    clean = str(target or "").strip().casefold()
    if clean.isdecimal():
        idx, entry, err = pool.resolve_target(target)
        return pool, idx, entry, err
    overrides = load_plugin_state()["label_overrides"]
    matches = []
    for i, candidate in enumerate(entries, start=1):
        identity = extract_account_identity(candidate.access_token)
        label = resolve_display_label(candidate.label, overrides.get(candidate.id), identity, fallback_index=i)
        if clean and clean in {label.casefold(), identity.email.casefold(), candidate.label.casefold()}:
            matches.append((i, candidate))
    if len(matches) == 1:
        return pool, *matches[0], None
    if matches:
        return pool, None, None, "Ambiguous account. Use its slot number or ID."
    return pool, None, None, f"No Codex account matching '{target}'."


def _move_priority(pool, entry_id, priority, origin, state):
    entries = pool.entries()
    order = [row.id for row in entries]
    if entry_id not in order:
        return None, False
    old = order.index(entry_id)
    if old == priority:
        return entries[old], True
    order.insert(priority, order.pop(old))
    try:
        pool.move_entry(entry_id, priority)
    except OSError:
        logger.warning("Priority write interrupted, checking persisted order")
    actual = load_pool(CODEX_PROVIDER_ID).entries()
    if [row.id for row in actual] != order:
        return None, False
    _record_event(state, origin, priority + 1, from_slot=old + 1)
    try:
        save_plugin_state(state)
    except OSError:
        logger.warning("Priority changed but history could not be saved")
        return actual[priority], False
    return actual[priority], True


def promote_account(
    target: PoolTarget, priority: int = 0, *, origin: str | None = None, expected_order: list[str] | None = None,
) -> dict[str, Any]:
    with locked_pool():
        pool, idx, entry, err = _resolve_pool_target(target)
        if entry is None:
            return {"ok": False, "error": err or "Account not found."}
        if origin == "arrow" and (
            expected_order != [e.id for e in pool.entries()] or abs(priority - (idx - 1)) != 1
        ):
            return {"ok": False, "conflict": "order_changed", "error": "Account order changed. Refresh and retry."}
        if entry.last_status == STATUS_DEAD:
            return {"ok": False, "error": "Cannot promote a disconnected account; re-authenticate it first."}

        state = load_plugin_state()
        overrides = state["label_overrides"]
        if type(priority) is not int or not 0 <= priority < len(pool.entries()):
            return {"ok": False, "error": "Slot must be within the current account list."}
        kind = "move" if priority else "promote"
        if origin in ("arrow", "move"):
            kind = origin
        moved, recorded = _move_priority(pool, entry.id, priority, kind, state)
        if moved is None:
            return {"ok": False, "error": "Failed to move account in credential pool."}

    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("priority")
    identity = extract_account_identity(moved.access_token)
    display_label = resolve_display_label(moved.label, overrides.get(moved.id), identity, fallback_index=idx or 1)
    return {"ok": True, "data": {"id": moved.id, "priority": moved.priority, "label": display_label, "history_saved": recorded}}


def _park_reasons(entry_id):
    view = _pool_snapshot(read_only=True, config=load_config()).overview
    account = next((a for a in view["accounts"] if a["id"] == entry_id), None)
    reasons = set()
    if account and account["assigned_seat_id"] == view["chat_model"]["provider"]:
        reasons.add("pinned")
    if account and account["eligible"] and view["summary"]["eligible"] == 1:
        reasons.add("last")
    return reasons


def _set_parked(target: PoolTarget, parked: bool, confirmations: set[str] | None = None) -> dict[str, Any]:
    with locked_pool():
        if parked and confirmations is not None and isinstance(target, AccountId):
            if _park_reasons(target.value) != confirmations:
                return {"ok": False, "conflict": "park_changed", "error": "Review the account before turning it off."}
        pool, _idx, entry, err = _resolve_pool_target(target)
        if entry is None:
            return {"ok": False, "error": err or "Account not found."}
        if parked and entry.last_status == STATUS_DEAD:
            return {"ok": False, "error": "Reconnect this account first."}
        state = load_plugin_state()
        parked_ids = set(state["parked_ids"])
        in_store = entry.last_error_reason == PARKED_REASON
        raw_cfg, reserve_unknown = _read_config_strict()
        settings_snapshot = _plugin_settings(raw_cfg)
        reserve = {"session": None, "weekly": None} if reserve_unknown else reserve_policy(settings_snapshot)
        if (entry.id in parked_ids) == in_store == parked:
            status, _, _ = account_status(
                entry, parked_ids, time.time(), cached_q=state["quota_cache"].get(entry.id),
                reserve=reserve, preserve_existing_reserve=reserve_unknown,
            )
            return {"ok": True, "data": {"id": entry.id, "status": status}}
        if parked:
            deadline = runtime_deadline(entry, sum(e.last_status != STATUS_DEAD for e in pool.entries()) <= 1)
            if deadline and deadline > time.time():
                # Hermes replaces the native deadline with the park deadline in a separate file.
                _hold_runtime(state, entry, deadline)
                save_plugin_state(state)
            parked_ids.add(entry.id)
        else:
            parked_ids.discard(entry.id)
        state["parked_ids"] = sorted(parked_ids)
        auto_ping.rearm(state["auto_ping"].get(entry.id))
        if not parked:
            # Keep Hermes parked until the switch and the new worker generation are durable.
            save_plugin_state(state)
        before_reconcile = (
            dict(state["runtime_until"]),
            {k: dict(v) for k, v in state["runtime_meta"].items()},
            {k: dict(v) for k, v in state["quota_cache"].items()},
        )
        try:
            reconcile_pauses(
                state, pool.entries(), unpark_id=None if parked else entry.id,
                persist_state=save_plugin_state, reserve=reserve, preserve_existing_reserve=reserve_unknown,
            )
        except (OSError, PoolConflict):
            if not parked:
                _restore_park_marker(entry.id)
            raise
        reconcile_state_changed = (state["runtime_until"], state["runtime_meta"], state["quota_cache"]) != before_reconcile
        entries = load_pool(CODEX_PROVIDER_ID).entries()
        live = next((e for e in entries if e.id == entry.id), None)
        if live is not None and (live.last_error_reason == PARKED_REASON) != parked:
            if not parked:
                _restore_park_marker(entry.id)
            return {"ok": False, "error": "Account status changed. Refresh and retry."}
        _, seats_changed = _ensure_seat_map(entries, state)
        if parked or reconcile_state_changed or seats_changed:
            save_plugin_state(state)
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    if live is None:
        notify_state_updated("remove")
        return {"ok": False, "error": "The account was removed during the update. Refresh the account list."}
    if not parked and live.last_status != STATUS_DEAD:
        ttl = settings_snapshot["quota_refresh_minutes"] * 60
        if inspect_quota(state["quota_cache"].get(entry.id), time.time(), ttl, entry=live, reserve=reserve)["is_stale"]:
            refresh_quotas(entry_id=entry.id)
            state = load_plugin_state()
    notify_state_updated("park" if parked else "unpark")
    status, _, _ = account_status(live, parked_ids, time.time(), cached_q=state["quota_cache"].get(entry.id), reserve=reserve)
    return {"ok": True, "data": {"id": entry.id, "status": status}}


def _restore_park_marker(entry_id):
    live = load_pool(CODEX_PROVIDER_ID).entries()
    if any(e.id == entry_id and e.last_error_reason == PARKED_REASON for e in live):
        state = load_plugin_state()
        state["parked_ids"] = sorted(set(state["parked_ids"]) | {entry_id})
        save_plugin_state(state)


def park_account(target: PoolTarget, *, confirmations: set[str] | None = None) -> dict[str, Any]:
    return _set_parked(target, True, confirmations)


def unpark_account(target: PoolTarget) -> dict[str, Any]:
    return _set_parked(target, False)


def reset_runtime_cooldown(
    target: PoolTarget,
    *,
    expected_until: float | None = None,
    expected_reason: str | None = None,
) -> dict[str, Any]:
    with locked_pool():
        pool, _idx, entry, err = _resolve_pool_target(target)
        if entry is None:
            return {"ok": False, "error": err or "account_not_found"}
        state = load_plugin_state()
        parked = set(state["parked_ids"])
        now = time.time()
        if entry.last_status == STATUS_DEAD or is_entry_parked(entry, parked):
            return {"ok": False, "error": "Reconnect or unpark this account first."}
        entries = pool.entries()
        sole = sum(e.last_status != STATUS_DEAD for e in entries) <= 1
        cached_q, _, _ = normalize_quota_cache(entry, state["quota_cache"].get(entry.id))
        reserve, reserve_unknown = _read_reserve_policy_strict()
        eff_status, _, _ = account_status(
            entry, parked, now, cached_q=cached_q, sole_credential=sole,
            reserve=reserve, preserve_existing_reserve=reserve_unknown,
        )
        runtime_info = (
            None
            if matches_own_refresh_bench(entry, cached_q)
            else classify_runtime_cooldown(entry, now, sole=sole)
        )
        if eff_status != "exhausted" or runtime_info is None:
            if expected_until is not None or expected_reason is not None:
                return {"ok": False, "conflict": "cooldown_changed", "error": "Account cooldown changed. Refresh and retry."}
            return {"ok": False, "error": "Account is not in a runtime cooldown."}
        until, _provenance = runtime_info
        if (
            (expected_until is not None and not (abs(until - expected_until) <= 1.0))
            or (expected_reason is not None and (entry.last_error_reason or "") != expected_reason)
        ):
            return {"ok": False, "conflict": "cooldown_changed", "error": "Account cooldown changed. Refresh and retry."}
        cleared_entry = clear_runtime_pause(entry, now)
        applied = save_pool_changes(entries, [cleared_entry], clear_ids=[entry.id])
        if entry.id not in applied:
            return {"ok": False, "conflict": "cooldown_changed", "error": "The account changed or was removed during reset."}
        dropped = _drop_runtime(state, entry.id)
        reconciled = reconcile_pauses(
            state, persist_state=save_plugin_state, reserve=reserve, preserve_existing_reserve=reserve_unknown,
        )
        if reconciled or dropped:
            save_plugin_state(state)
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("reset")
    return {"ok": True, "data": {"id": entry.id, "cleared": 1}}


def reset_account_cooldown(target: PoolTarget | None = None, *, model: str | None = None) -> dict[str, Any]:
    if isinstance(target, str) and not target.strip():
        return {"ok": False, "error": "Provide an account or omit the target."}
    if model is not None and (target is None or not model.strip()):
        return {"ok": False, "error": "Provide an account and model."}
    with locked_pool():
        state = load_plugin_state()
        parked = set(state["parked_ids"])
        if target is not None:
            pool, _idx, entry, err = _resolve_pool_target(target)
            if entry is None:
                return {"ok": False, "error": err or "Account not found."}
            if entry.last_status == STATUS_DEAD or is_entry_parked(entry, parked):
                return {"ok": False, "error": "Reconnect or unpark this account first."}
            targets = [entry]
        else:
            pool = load_pool(CODEX_PROVIDER_ID)
            targets = [e for e in pool.entries() if e.last_status != STATUS_DEAD and not is_entry_parked(e, parked)]
        dropped = False
        if model:
            if not target or model not in (entry.model_cooldowns or {}):
                return {"ok": False, "error": "The model restriction is no longer present."}
            updated = replace(
                entry, model_cooldowns={k: v for k, v in entry.model_cooldowns.items() if k != model} or None,
                model_cooldown_kinds={k: v for k, v in (entry.model_cooldown_kinds or {}).items() if k != model} or None,
                status_cleared_at=time.time(),
            )
            if entry.id not in save_pool_changes(pool.entries(), [updated], clear_ids=[entry.id]):
                return {"ok": False, "error": "The account was removed during reset."}
            cleared = 1
        else:
            cleared = 0
            for e in targets:
                if e.last_status == STATUS_EXHAUSTED or e.model_cooldowns:
                    if pool.reset_status(e.id) is not None:
                        cleared += 1
                        dropped |= _drop_runtime(state, e.id)
        reserve, reserve_unknown = _read_reserve_policy_strict()
        if reconcile_pauses(
            state, persist_state=save_plugin_state, reserve=reserve, preserve_existing_reserve=reserve_unknown,
        ) or dropped:
            save_plugin_state(state)
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("reset")
    return {"ok": True, "data": {"cleared": cleared, **({"id": entry.id} if target else {})}}


def _reset_choice(entries, state, model, now):
    if _redemption_pending(state, now):
        return None, "reset_pending"
    parked = set(state["parked_ids"])
    if any(is_entry_parked(entry, parked) for entry in entries):
        return None, "parked"
    if borrowed_pool_root(CODEX_PROVIDER_ID) is not None:
        return None, "borrowed"
    if not model or not entries:
        return None, "unavailable"
    candidate = None
    for entry in entries:
        data, _, _ = normalize_quota_cache(entry, state["quota_cache"].get(entry.id))
        quota = inspect_quota(data, now, 60, entry=entry)
        if entry.last_status == STATUS_DEAD or quota["auth_failed"]:
            return None, "reconnect"
        if max(runtime_deadline(entry, len(entries) == 1) or 0, state["runtime_until"].get(entry.id, 0)) > now:
            return None, "cooldown"
        if quota["uncertain"] or not quota["quota_exhausted"] or not quota["exhausted_remaining"]:
            return None, "quota"
        if not candidate and data.get("banked_resets", 0) > 0 and not model_cooldown_until(entry, model):
            candidate = entry.id
    return candidate, None if candidate else "no_credit"


def _redemption_pending(state, now, *, ping_entry_id=None):
    receipt = state.get("redemption") or {}
    if not receipt:
        return False
    if receipt["status"] == "preparing":
        if not _preparation_only(receipt):
            return True
        with try_profile_lock("reset.lock") as free:
            return not free
    latest = state["quota_cache"].get(receipt["id"], {})
    if now < receipt["at"] + 120:
        return True
    if ping_entry_id and receipt["id"] and ping_entry_id != receipt["id"] and now >= receipt["until"]:
        return False
    if not latest and receipt["id"] not in state["seat_slugs"]:
        return now < receipt["until"]
    if latest.get("last_error") or (latest.get("fetched_at") or 0) <= receipt["at"]:
        return True
    return inspect_quota(latest, now)["quota_exhausted"] and now < receipt["until"]


def maybe_redeem_reset(model: str | None = None):
    if not model or not read_plugin_settings()["auto_redeem_reset"]:
        return
    provider, default = _read_current_main_model(load_config())
    if provider != CODEX_PROVIDER_ID or model != default:
        return
    entries = load_pool(CODEX_PROVIDER_ID).entries()
    state = load_plugin_state()
    if _redemption_pending(state, time.time()):
        return
    if not any(state["quota_cache"].get(e.id, {}).get("banked_resets", 0) > 0 for e in entries):
        return
    parked = set(state["parked_ids"])
    if not entries or not all(
        e.last_status != STATUS_DEAD and not is_entry_parked(e, parked)
        and not state["quota_cache"].get(e.id, {}).get("last_error")
        and inspect_quota(state["quota_cache"].get(e.id), time.time(), entry=e)["quota_exhausted"]
        for e in entries
    ):
        return
    refreshed = refresh_quotas(force=True)["data"]
    if set(refreshed["updated_ids"]) != {e.id for e in entries}:
        return
    target, _ = _reset_choice(load_pool(CODEX_PROVIDER_ID).entries(), load_plugin_state(), default, time.time())
    if target:
        return redeem_account_reset(AccountId(target), automatic_model=default)


def _auto_reset_allowed(entries, state, entry_id, model, now):
    provider, default = _read_current_main_model(load_config())
    return (
        read_plugin_settings()["auto_redeem_reset"]
        and provider == CODEX_PROVIDER_ID and default == model
        and _reset_choice(entries, state, model, now)[0] == entry_id
    )


def redeem_account_reset(target: PoolTarget, *, force: bool = False, automatic_model: str | None = None) -> dict[str, Any]:
    with try_profile_lock("reset.lock") as acquired:
        if not acquired:
            return {"ok": False, "error": "A reset is already in progress."}
        return _redeem_reserved(target, force, automatic_model)


def _redeem_reserved(target, force, automatic_model):
    with locked_pool():
        pool, _, entry, err = _resolve_pool_target(target)
        if entry is None:
            return {"ok": False, "error": err or "Account not found."}
        state = load_plugin_state()
        now = time.time()
        status, _, _ = account_status(entry, set(state["parked_ids"]), now, cached_q=state["quota_cache"].get(entry.id))
        if status in {"dead", "parked"}:
            return {"ok": False, "error": "Unpark or reconnect the account before redeeming a reset."}
        # The previous preparing owner exited without persisting permission to dispatch.
        if _preparation_only(state["redemption"]):
            state["redemption"] = {}
        if _redemption_pending(state, now):
            return {"ok": False, "error": "A reset is pending. Refresh quota before trying again."}
        if automatic_model and (force or not _auto_reset_allowed(pool.entries(), state, entry.id, automatic_model, now)):
            return {"ok": False, "error": "Pool eligibility changed."}
        owner = borrowed_pool_root(CODEX_PROVIDER_ID)
        principal = extract_account_identity(entry.access_token).principal_key
        info = inspect_quota(state["quota_cache"].get(entry.id), now, entry=entry)
        receipt = {
            "id": entry.id, "at": now, "until": info["exhausted_until"] or now + 3600,
            "status": "preparing", "attempt": uuid.uuid4().hex,
        }
        state["redemption"] = receipt
        save_plugin_state(state)

    try:
        prepared, token = _prepare_entry_token(pool, entry)
    except Exception as exc:
        logger.warning("Reset preparation failed (%s)", type(exc).__name__)
        prepared, token = entry, ""

    with locked_pool():
        state = load_plugin_state()
        if state["redemption"] != receipt:
            return {"ok": False, "error": "Reset request superseded."}
        current_pool, idx, live, _ = _resolve_pool_target(AccountId(entry.id))
        now = time.time()
        identity = extract_account_identity(token)
        ready = (
            live is not None and account_status(live, set(state["parked_ids"]), now, cached_q=state["quota_cache"].get(live.id))[0] not in {"dead", "parked"}
            and prepared.id == live.id and token and live.runtime_api_key == token
            and live.refresh_token == prepared.refresh_token and not identity.is_expiring(0)
            and principal and identity.principal_key == principal and borrowed_pool_root(CODEX_PROVIDER_ID) == owner
        )
        if ready and automatic_model:
            # Only this exact pending receipt can be ignored during the final eligibility check.
            ready = _auto_reset_allowed(current_pool.entries(), {**state, "redemption": {}}, live.id, automatic_model, now)
        if not ready:
            state["redemption"] = {}
            save_plugin_state(state)
            return {"ok": False, "error": "Account or pool eligibility changed. Refresh and retry."}
        receipt = {**receipt, "at": now, "status": "pending"}
        state["redemption"] = receipt
        save_plugin_state(state)
        base_url = live.runtime_base_url or live.base_url or CODEX_DEFAULT_BASE_URL
    try:
        result = redeem_codex_reset_credit(base_url=base_url, api_key=token, force=force)
    except Exception:
        result = None
    status = result.status if result else "unavailable"
    success = status in {"reset", "already_redeemed"}
    with locked_pool():
        state = load_plugin_state()
        if state["redemption"] == receipt:
            if success:
                state["redemption"]["status"] = "reset"
                previous = state["quota_cache"].get(entry.id, {})
                windows = {
                    name: previous.get(f"{name}_reset_at") for name in ("session", "weekly")
                    if previous.get(f"{name}_used_pct") == 100
                }
                state["quota_cache"][entry.id] = {
                    "invalidated_at": time.time(), "banked_resets": result.available_count, "reset_windows": windows,
                }
                _record_event(state, "auto_reset" if automatic_model else "reset", idx)
            elif status == "unavailable":
                state["redemption"]["status"] = "unknown"
                _record_event(state, "reset_unknown", idx)
            else:
                state["redemption"] = {}
            if success:
                clear_held_quota_runtime(state, entry.id)
            save_plugin_state(state)
            reserve, reserve_unknown = _read_reserve_policy_strict()
            if success and reconcile_pauses(
                state, persist_state=save_plugin_state, reserve=reserve, preserve_existing_reserve=reserve_unknown,
            ):
                save_plugin_state(state)
    if not success:
        notify_state_updated("reset_check")
        return {
            "ok": False, "code": status,
            "error": result.message if result and status != "unavailable" else "Reset unconfirmed. Check quota before retrying.",
            "available_count": result.available_count if result else None,
        }
    refresh_quotas(entry_id=entry.id, force=True)
    display_label = resolve_display_label(
        entry.label, state["label_overrides"].get(entry.id), extract_account_identity(token), fallback_index=idx or 1,
    )
    return {
        "ok": True,
        "data": {
            "id": entry.id, "label": display_label, "status": status, "message": result.message,
            "available_count": result.available_count, "windows_reset": result.windows_reset,
        },
    }


def rename_account(target: PoolTarget, new_label: str) -> dict[str, Any]:
    clean_label = truncate_codepoints(normalize_nfc(new_label), 40)
    if not clean_label:
        return {"ok": False, "error": "Account label cannot be empty."}

    with locked_pool():
        pool, _idx, entry, err = _resolve_pool_target(target)
        if entry is None:
            return {"ok": False, "error": err or "Account not found."}

        entries = pool.entries()
        state = load_plugin_state()
        _ensure_seat_map(entries, state)
        if entry.source != "device_code" and clean_label != entry.label:
            if entry.id not in save_pool_changes(entries, [replace(entry, label=clean_label)]):
                return {"ok": False, "error": "The account was removed during rename."}
        state["label_overrides"][entry.id] = clean_label
        save_plugin_state(state)

    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("rename")
    return {"ok": True, "data": {"id": entry.id, "label": clean_label}}


def remove_account(target: PoolTarget) -> dict[str, Any]:
    with locked_pool():
        pool, idx, entry, err = _resolve_pool_target(target)
        if entry is None or idx is None:
            return {"ok": False, "error": err or "Account not found."}
        if entry.source == "device_code":
            return {
                "ok": False,
                "error": (
                    "This is Hermes's primary connected account from Settings > Providers > Accounts. "
                    "Turn the account off here to exclude it from rotation, or remove it in Settings > Providers > Accounts."
                ),
            }

        state = load_plugin_state()
        removed = pool.remove_index(idx)
        if removed is None:
            return {"ok": False, "error": "Could not remove account from credential pool."}

        removed_override = state["label_overrides"].get(removed.id)
        _ensure_seat_map(pool.entries(), state)
        save_plugin_state(state)

    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("remove")
    identity = extract_account_identity(removed.access_token)
    label = resolve_display_label(removed.label, removed_override, identity, fallback_index=idx)
    return {"ok": True, "data": {"id": removed.id, "label": label}}


def balance_least_used(*, refresh_if_stale: bool = False) -> dict[str, Any]:
    if refresh_if_stale:
        refresh_quotas(force=False)
    with locked_pool():
        result = _balance_locked()
    if result["ok"] and result["data"]["changed"]:
        from .virtual_providers import sync_virtual_providers

        sync_virtual_providers()
        notify_state_updated("balance")
    return result


def _balance_locked():
    accounts = _pool_snapshot().overview["accounts"]
    if len(accounts) <= 1:
        return {"ok": True, "data": {"changed": False, "reason": "single", "message": "Pool has fewer than 2 accounts."}}

    healthy = [a for a in accounts if a["eligible"] and not a["quota"]["uncertain"]]
    if not healthy:
        return {
            "ok": False,
            "error": "No eligible account has verified quota. Refresh quota and retry.",
        }

    windows = [
        field for field in ("weekly_used_pct", "session_used_pct")
        if all(valid_percent(account["quota"][field]) for account in healthy)
    ]
    if not windows:
        return {"ok": True, "data": {
            "changed": False, "reason": "incomparable",
            "message": "Priority kept. These accounts have no comparable quota window.",
        }}

    def score(account):
        usage = tuple(account["quota"][field] for field in windows)
        return usage, account["request_count"], account["priority"]

    winner = min(healthy, key=score)
    winner_label = winner["label"]
    if winner["priority"] == 0:
        return {
            "ok": True,
            "data": {
                "changed": False,
                "id": winner["id"],
                "label": winner_label,
                "message": f"'{winner_label}' is already at priority #1.",
            },
        }

    moved, recorded = _move_priority(load_pool(CODEX_PROVIDER_ID), winner["id"], 0, "balance", load_plugin_state())
    if moved is None:
        return {"ok": False, "error": "Could not update pool priority."}
    return {
        "ok": True,
        "data": {
            "changed": True,
            "id": moved.id,
            "label": winner_label,
            "history_saved": recorded,
            "message": f"Promoted least-used account '{winner_label}' to priority #1.",
        },
    }


def activate_chat_model(*, provider: str = CODEX_PROVIDER_ID, model: str = "") -> dict[str, Any]:
    """Switch Hermes's main default chat model to the shared Codex pool or an active `codex-<seat>` virtual provider."""
    from .virtual_providers import sync_virtual_providers

    active_seats = set(sync_virtual_providers())
    target_provider = str(provider or CODEX_PROVIDER_ID).strip().lower() or CODEX_PROVIDER_ID
    target_model = str(model or "").strip()
    if "/" in target_model:
        return {
            "ok": False,
            "error": f"Model '{target_model}' is not a valid OpenAI Codex model slug.",
        }
    try:
        with locked_pool():
            cfg = load_config()
            overview = _pool_snapshot(read_only=True, config=cfg).overview
            target_model = target_model or _recommended_codex_model(overview["chat_model"]["available_models"])
            shared = target_provider == CODEX_PROVIDER_ID
            eligible = any(
                row["status"] == "ok"
                and (shared or row["virtual_provider_id"] == target_provider)
                and all(limit["model"] != target_model for limit in row["model_cooldowns"])
                for row in overview["accounts"]
            )
            if not eligible or (not shared and target_provider not in active_seats):
                return {
                    "ok": False, "conflict": "selection_changed",
                    "error": "The selected account or model is unavailable. Check the account list and try again.",
                }
            prev_block = cfg.get("model")
            next_block = dict(prev_block) if isinstance(prev_block, dict) else {}
            prev_provider = str(next_block.get("provider") or "").strip().lower()
            for stale_key in ("model", "base_url", "api_key", "api", "key_env", "api_key_env"):
                next_block.pop(stale_key, None)
            if prev_provider != target_provider:
                next_block.pop("context_length", None)
            next_block["default"] = target_model
            next_block["provider"] = target_provider
            next_block["api_mode"] = "codex_responses"
            cfg["model"] = next_block
            save_config(cfg)
    except StateUnavailable:
        raise
    except Exception as exc:
        return {"ok": False, "error": f"Could not update main chat model: {exc}"}

    notify_state_updated("activate_model")
    return {
        "ok": True,
        "data": {
            "provider": target_provider,
            "model": target_model,
        },
    }


def complete_oauth_login(info: dict[str, Any]) -> None:
    """Refresh quota, sync virtual seats, and broadcast state update after an OAuth sign-in settles."""
    account_id = info.get("id")
    if account_id and info.get("outcome") in {"added", "reauthenticated"}:
        _refresh_accounts({str(account_id)}, force=True, reason="oauth_completed")


def import_accounts_from_json(
    raw_payload: Any,
    *,
    label: str = "",
    target_entry_id: str = "",
) -> dict[str, Any]:
    """Import 1 or more Codex OAuth accounts from JSON, then refresh their quotas and sync virtual seats once."""
    from .oauth_flow import import_oauth_json_payload

    res = import_oauth_json_payload(raw_payload, default_label=label, target_entry_id=target_entry_id)
    if res.get("ok") and res["data"]["committed_ids"]:
        _refresh_accounts(set(res["data"]["committed_ids"]), force=True, reason="json_import")
    return res


def import_accounts_from_file(
    file_path: str | Path,
    *,
    label: str = "",
    target_entry_id: str = "",
) -> dict[str, Any]:
    path = Path(file_path).expanduser()
    if not path.is_file():
        return {"ok": False, "error": f"JSON file not found: {path}"}
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return {"ok": False, "error": f"Could not read JSON file '{path.name}': {exc}"}
    return import_accounts_from_json(raw_text, label=label, target_entry_id=target_entry_id)


def notify_state_updated(reason: str = "updated") -> None:
    if "tui_gateway.server" not in sys.modules:
        return
    try:
        broadcast_plugin_event(PLUGIN_ID, "updated", {
            "reason": reason, "ts": time.time(), "observed_us": time.monotonic_ns() // 1000,
        })
    except Exception:
        logger.debug("Could not broadcast codex-multi-account event", exc_info=True)
