"""Single-source pool operations, quota caching, banked-reset redemption, parking, and strategy management over `credential_pool['openai-codex']`."""

from __future__ import annotations

import logging
from pathlib import Path
import sys
import time
from dataclasses import replace
from datetime import datetime
from typing import Any

from agent.account_usage import fetch_account_usage, redeem_codex_reset_credit
from agent.credential_pool import (
    EXHAUSTED_TTL_401_SECONDS,
    EXHAUSTED_TTL_429_SECONDS,
    EXHAUSTED_TTL_DEFAULT_SECONDS,
    EXHAUSTED_TTL_SOLE_CREDENTIAL_SECONDS,
    FAILURE_REASON_BILLING,
    FAILURE_REASON_BILLING_UNVERIFIED,
    STATUS_DEAD,
    STATUS_EXHAUSTED,
    STRATEGY_FILL_FIRST,
    SUPPORTED_POOL_STRATEGIES,
    PooledCredential,
    get_pool_strategy,
    load_pool,
    persist_pool_entries,
)
from hermes_cli.config import load_config, save_config
from hermes_cli.plugin_events import broadcast_plugin_event
from plugins.plugin_storage import plugin_data_dir
from utils import atomic_json_write, read_json_or_empty

from . import CODEX_DEFAULT_BASE_URL, CODEX_PROVIDER_ID, PLUGIN_ID, SHARED_RUNTIME
from .jwt_meta import (
    GENERIC_SEAT_IDS,
    build_seat_provider_id,
    extract_account_identity,
    is_generic_auth_label,
    normalize_nfc,
    resolve_display_label,
    truncate_codepoints,
)

logger = logging.getLogger(__name__)

_STATE_LOCK = SHARED_RUNTIME.state_lock
PARKED_REASON = "parked_by_user"
PARK_DURATION_SECONDS = 365 * 86400
PROACTIVE_QUOTA_REASON = "proactive_window_pause"
PROACTIVE_QUOTA_MSG_PREFIX = "Paused until OpenAI window reset ("
QUOTA_EXHAUSTED_THRESHOLD = 100.0
UNBOUNDED_EXHAUSTION_MAX_AGE_S = 3600.0
FAILED_FETCH_RETRY_COOLDOWN_S = 60.0
SUPPORTED_UI_LANGUAGES = frozenset({"auto", "vi", "en"})
DEFAULT_CODEX_FALLBACK_MODEL = "gpt-6-sol"
DEFAULT_SETTINGS: dict[str, Any] = {
    "expose_account_providers": True,
    "auto_promote_least_used": False,
    "quota_refresh_minutes": 5,
    "ui_language": "auto",
}


def _state_file_path():
    return plugin_data_dir(PLUGIN_ID) / "state.json"


def load_plugin_state() -> dict[str, Any]:
    with _STATE_LOCK:
        raw = read_json_or_empty(_state_file_path())
        data = dict(raw) if isinstance(raw, dict) else {}
        return {
            "parked_ids": [str(x) for x in (data.get("parked_ids") or []) if x],
            "label_overrides": {
                str(k): str(v) for k, v in (data.get("label_overrides") or {}).items() if k and v
            },
            "seat_slugs": {
                str(k): str(v) for k, v in (data.get("seat_slugs") or {}).items() if k and v
            },
            "registered_seat_ids": [str(x) for x in (data.get("registered_seat_ids") or []) if x],
            "quota_cache": dict(data.get("quota_cache") or {}),
        }


def save_plugin_state(state: dict[str, Any]) -> None:
    with _STATE_LOCK:
        atomic_json_write(_state_file_path(), state)


def read_plugin_settings() -> dict[str, Any]:
    try:
        cfg = load_config() or {}
    except Exception:
        cfg = {}
    entries = (cfg.get("plugins") or {}).get("entries") or {}
    plugin_entry = entries.get(PLUGIN_ID) if isinstance(entries, dict) else None
    raw_settings = plugin_entry.get("settings") if isinstance(plugin_entry, dict) else None
    settings = dict(DEFAULT_SETTINGS)
    if isinstance(raw_settings, dict):
        if "expose_account_providers" in raw_settings:
            settings["expose_account_providers"] = bool(raw_settings["expose_account_providers"])
        if "auto_promote_least_used" in raw_settings:
            settings["auto_promote_least_used"] = bool(raw_settings["auto_promote_least_used"])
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
    return settings


def update_plugin_settings(updates: dict[str, Any]) -> dict[str, Any]:
    cfg = load_config()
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
        settings_block["expose_account_providers"] = bool(updates["expose_account_providers"])
    if "auto_promote_least_used" in updates and updates["auto_promote_least_used"] is not None:
        settings_block["auto_promote_least_used"] = bool(updates["auto_promote_least_used"])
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

    save_config(cfg)
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("settings")
    return {"ok": True, "data": read_plugin_settings()}


def set_pool_strategy(strategy: str) -> dict[str, Any]:
    clean = str(strategy or "").strip().lower()
    if clean not in SUPPORTED_POOL_STRATEGIES:
        allowed = ", ".join(sorted(SUPPORTED_POOL_STRATEGIES))
        return {"ok": False, "error": f"Unsupported strategy '{strategy}'. Expected one of: {allowed}."}
    cfg = load_config()
    strategies = cfg.setdefault("credential_pool_strategies", {})
    if not isinstance(strategies, dict):
        strategies = {}
        cfg["credential_pool_strategies"] = strategies
    strategies[CODEX_PROVIDER_ID] = clean
    save_config(cfg)
    notify_state_updated("strategy")
    return {"ok": True, "data": {"strategy": clean}}


def _parse_timestamp_seconds(raw: Any) -> float | None:
    if isinstance(raw, (int, float)):
        return float(raw) if raw > 0 else None
    if isinstance(raw, str) and raw.strip():
        text = raw.strip()
        try:
            return float(text)
        except ValueError:
            pass
        try:
            iso = text[:-1] + "+00:00" if text.endswith("Z") else text
            return datetime.fromisoformat(iso).timestamp()
        except ValueError:
            return None
    return None


def _entry_cooldown_until(entry: PooledCredential, *, sole_credential: bool) -> float | None:
    explicit_until = _parse_timestamp_seconds(entry.last_error_reset_at)
    if explicit_until is not None:
        return explicit_until
    status_at = _parse_timestamp_seconds(entry.last_status_at)
    if status_at is None:
        return None
    code = entry.last_error_code
    reason = entry.failure_reason
    if code == 401:
        ttl = EXHAUSTED_TTL_401_SECONDS
    else:
        base = EXHAUSTED_TTL_429_SECONDS if code == 429 else EXHAUSTED_TTL_DEFAULT_SECONDS
        if reason == FAILURE_REASON_BILLING_UNVERIFIED and code != 402:
            ttl = min(base, EXHAUSTED_TTL_SOLE_CREDENTIAL_SECONDS)
        elif sole_credential and code != 402 and reason != FAILURE_REASON_BILLING:
            ttl = min(base, EXHAUSTED_TTL_SOLE_CREDENTIAL_SECONDS)
        else:
            ttl = base
    return status_at + ttl


def _window_exhaustion_state(
    used_pct: Any,
    reset_iso: Any,
    fetched_at: Any,
    now: float,
) -> tuple[bool, int | None, bool]:
    """Return `(is_exhausted, remaining_seconds, reset_already_passed)` for one quota window."""
    reset_ts = _parse_timestamp_seconds(reset_iso)
    if reset_ts is not None and reset_ts <= now:
        return False, None, True
    if not isinstance(used_pct, (int, float)) or float(used_pct) < QUOTA_EXHAUSTED_THRESHOLD:
        return False, None, False
    if reset_ts is not None:
        return True, max(1, int(reset_ts - now)), False
    if isinstance(fetched_at, (int, float)) and (now - float(fetched_at)) < UNBOUNDED_EXHAUSTION_MAX_AGE_S:
        return True, None, False
    return False, None, True


def _inspect_cached_quota(cached_q: dict[str, Any] | None, now: float, ttl_seconds: int) -> dict[str, Any]:
    if not isinstance(cached_q, dict) or not cached_q:
        return {
            "quota_exhausted": False,
            "exhausted_window": None,
            "exhausted_remaining": None,
            "is_stale": True,
            "weekly_reset_passed": False,
            "session_reset_passed": False,
        }
    fetched_at = cached_q.get("fetched_at")
    weekly_exh, weekly_rem, weekly_passed = _window_exhaustion_state(
        cached_q.get("weekly_used_pct"),
        cached_q.get("weekly_reset_at"),
        fetched_at,
        now,
    )
    session_exh, session_rem, session_passed = _window_exhaustion_state(
        cached_q.get("session_used_pct"),
        cached_q.get("session_reset_at"),
        fetched_at,
        now,
    )
    quota_exhausted = weekly_exh or session_exh
    exhausted_window = "7d" if weekly_exh else ("5h" if session_exh else None)
    if weekly_exh and session_exh:
        known = [r for r in (weekly_rem, session_rem) if r is not None]
        exhausted_remaining = max(known) if known else None
    elif weekly_exh:
        exhausted_remaining = weekly_rem
    elif session_exh:
        exhausted_remaining = session_rem
    else:
        exhausted_remaining = None

    last_attempt = cached_q.get("last_attempt_at")
    recently_failed = (
        isinstance(last_attempt, (int, float)) and (now - float(last_attempt)) < FAILED_FETCH_RETRY_COOLDOWN_S
    )
    age_expired = not isinstance(fetched_at, (int, float)) or (now - float(fetched_at)) >= ttl_seconds
    is_stale = (age_expired or weekly_passed or session_passed) and not recently_failed
    return {
        "quota_exhausted": quota_exhausted,
        "exhausted_window": exhausted_window,
        "exhausted_remaining": exhausted_remaining,
        "is_stale": is_stale,
        "weekly_reset_passed": weekly_passed,
        "session_reset_passed": session_passed,
    }


def is_entry_parked(entry: PooledCredential, parked_ids: set[str] | None = None) -> bool:
    if (entry.last_error_reason or "") == PARKED_REASON:
        return True
    if parked_ids is None:
        parked_ids = set(load_plugin_state().get("parked_ids") or [])
    return entry.id in parked_ids


def _is_proactive_quota_bench(entry: PooledCredential) -> bool:
    return entry.last_status == STATUS_EXHAUSTED and str(entry.last_error_message or "").startswith(
        PROACTIVE_QUOTA_MSG_PREFIX
    )


def _entry_effective_status(
    entry: PooledCredential,
    parked_ids: set[str],
    now: float,
    *,
    cached_q: dict[str, Any] | None = None,
    sole_credential: bool = False,
) -> tuple[str, int | None, str | None]:
    if is_entry_parked(entry, parked_ids):
        return "parked", None, None
    if entry.last_status == STATUS_DEAD:
        return "dead", None, None
    q_info = _inspect_cached_quota(cached_q, now, ttl_seconds=300)
    if q_info["quota_exhausted"]:
        return "quota_exhausted", q_info["exhausted_remaining"], q_info["exhausted_window"]
    if entry.last_status == STATUS_EXHAUSTED and not _is_proactive_quota_bench(entry):
        until = _entry_cooldown_until(entry, sole_credential=sole_credential)
        if until is not None:
            remaining = int(until - now)
            if remaining > 0:
                return "exhausted", remaining, "runtime_cooldown"
        else:
            return "exhausted", None, "runtime_cooldown"
    return "ok", None, None


def _ensure_seat_map(entries: list[PooledCredential], state: dict[str, Any]) -> tuple[dict[str, str], bool]:
    seat_slugs: dict[str, str] = dict(state.get("seat_slugs") or {})
    overrides: dict[str, str] = state.get("label_overrides") or {}
    entry_ids = {e.id for e in entries}
    changed = False

    for stale_id in [eid for eid in seat_slugs if eid not in entry_ids]:
        seat_slugs.pop(stale_id, None)
        changed = True

    used_ids: set[str] = set()
    for idx, entry in enumerate(entries, start=1):
        identity = extract_account_identity(entry.access_token)
        override_val = overrides.get(entry.id)
        display_label = resolve_display_label(entry.label, override_val, identity, fallback_index=idx)
        existing_slug = seat_slugs.get(entry.id)
        should_upgrade_generic_slug = (
            existing_slug in GENERIC_SEAT_IDS
            and not is_generic_auth_label(display_label)
            and normalize_nfc(override_val).lower() not in {"device_code", "loopback_pkce", "oauth"}
        )
        if existing_slug and existing_slug not in used_ids and not should_upgrade_generic_slug:
            used_ids.add(existing_slug)
            continue
        seat_slugs[entry.id] = build_seat_provider_id(display_label, entry.id, used_ids)
        changed = True

    registered = set(state.get("registered_seat_ids") or [])
    new_registered = sorted(registered | set(seat_slugs.values()))
    if new_registered != state.get("registered_seat_ids"):
        state["registered_seat_ids"] = new_registered
        changed = True
    if changed:
        state["seat_slugs"] = seat_slugs
    return seat_slugs, changed


def _extract_banked_resets(raw_payload: Any) -> int:
    if not isinstance(raw_payload, dict):
        return 0
    credits_block = raw_payload.get("rate_limit_reset_credits")
    if not isinstance(credits_block, dict):
        return 0
    count = credits_block.get("available_count")
    return max(0, int(count)) if isinstance(count, (int, float)) else 0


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
                    return refreshed, next_tok
        except Exception:
            logger.debug("Pre-usage token refresh failed for %s", entry.id, exc_info=True)
    return entry, token


def _fetch_single_entry_quota(pool: Any, entry: PooledCredential) -> dict[str, Any]:
    live_entry, token = _prepare_entry_token(pool, entry)
    if not token:
        return {"ok": False, "error": "Missing access token"}
    base_url = (live_entry.runtime_base_url or live_entry.base_url or CODEX_DEFAULT_BASE_URL).strip()
    identity = extract_account_identity(token)
    identity_id = f"codex:{identity.principal_key}" if identity.principal_key else None

    try:
        snapshot = fetch_account_usage(
            CODEX_PROVIDER_ID,
            base_url=base_url,
            api_key=token,
            read_only=True,
            identity_id=identity_id,
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    if snapshot is None:
        try:
            refreshed = pool.try_refresh_matching(credential_id=entry.id)
            next_tok = (refreshed.runtime_api_key or refreshed.access_token or "").strip() if refreshed else ""
            if refreshed is not None and next_tok and next_tok != token:
                next_identity = extract_account_identity(next_tok)
                next_id = f"codex:{next_identity.principal_key}" if next_identity.principal_key else identity_id
                snapshot = fetch_account_usage(
                    CODEX_PROVIDER_ID,
                    base_url=(refreshed.runtime_base_url or base_url).strip(),
                    api_key=next_tok,
                    read_only=True,
                    identity_id=next_id,
                )
        except Exception:
            logger.debug("Retry token refresh on empty usage snapshot failed for %s", entry.id, exc_info=True)

    if snapshot is None:
        return {"ok": False, "error": "Usage snapshot unavailable"}
    if snapshot.unavailable_reason and not snapshot.windows:
        return {"ok": False, "error": snapshot.unavailable_reason}

    session_used: float | None = None
    session_reset: str | None = None
    weekly_used: float | None = None
    weekly_reset: str | None = None
    extra_windows: list[dict[str, Any]] = []

    for window in snapshot.windows:
        w_label = (window.label or "").strip().lower()
        used_val = round(float(window.used_percent), 1) if isinstance(window.used_percent, (int, float)) else None
        reset_iso = window.reset_at.isoformat() if window.reset_at is not None else None
        if w_label == "session" and session_used is None:
            session_used = used_val
            session_reset = reset_iso
        elif w_label == "weekly" and weekly_used is None:
            weekly_used = used_val
            weekly_reset = reset_iso
        else:
            extra_windows.append({
                "label": window.label,
                "used_percent": used_val,
                "reset_at": reset_iso,
                "scope": window.scope,
            })

    return {
        "ok": True,
        "data": {
            "fetched_at": time.time(),
            "plan": snapshot.plan or "",
            "session_used_pct": session_used,
            "session_reset_at": session_reset,
            "weekly_used_pct": weekly_used,
            "weekly_reset_at": weekly_reset,
            "banked_resets": _extract_banked_resets(snapshot.raw),
            "details": _clean_usage_details(snapshot.details),
            "extra_windows": extra_windows,
            "unavailable_reason": snapshot.unavailable_reason,
        },
    }


def _usage_score(candidate: PooledCredential, quota_cache: dict[str, Any]) -> tuple[float, float, int, int]:
    q = quota_cache.get(candidate.id) if isinstance(quota_cache.get(candidate.id), dict) else {}
    weekly = q.get("weekly_used_pct")
    session = q.get("session_used_pct")
    weekly_score = float(weekly) if isinstance(weekly, (int, float)) else 50.0
    if isinstance(session, (int, float)):
        session_score = float(session)
    elif isinstance(weekly, (int, float)):
        session_score = 100.0 if float(weekly) >= QUOTA_EXHAUSTED_THRESHOLD else 0.0
    else:
        session_score = 50.0
    return (weekly_score, session_score, candidate.request_count, candidate.priority)


def _persist_benched_entries(benches: dict[str, tuple[str, str, float]]) -> bool:
    """Persist STATUS_EXHAUSTED rows via `persist_pool_entries()` without triggering synthetic pool selections."""
    if not benches:
        return False
    entries = load_pool(CODEX_PROVIDER_ID).entries()
    if not entries:
        return False
    now = time.time()
    token_bases = {e.id: (e.access_token, e.refresh_token) for e in entries}
    updated_entries: list[PooledCredential] = []
    changed = False
    for e in entries:
        spec = benches.get(e.id)
        if spec is None:
            updated_entries.append(e)
            continue
        reason, message, reset_ts = spec
        stamp = max(now, float(e.status_cleared_at or 0.0) + 0.001)
        updated_entries.append(
            replace(
                e,
                last_status=STATUS_EXHAUSTED,
                last_status_at=stamp,
                last_error_code=503,
                last_error_reason=reason,
                last_error_message=message,
                last_error_reset_at=reset_ts,
                extra={k: v for k, v in (e.extra or {}).items() if k != "failure_reason"},
            )
        )
        changed = True
    if not changed:
        return False
    persist_pool_entries(
        CODEX_PROVIDER_ID,
        [e.to_dict() for e in updated_entries],
        token_bases=token_bases,
        preserve_disk_order=True,
    )
    return True


def _sync_proactive_quota_benches(quota_cache: dict[str, Any]) -> bool:
    """Sync 100%-used quota windows into CredentialPool cooldowns so all four rotation strategies skip empty accounts."""
    pool = load_pool(CODEX_PROVIDER_ID)
    entries = pool.entries()
    if not entries:
        return False
    with _STATE_LOCK:
        parked_ids = set(load_plugin_state().get("parked_ids") or [])
    now = time.time()
    changed = False
    benches: dict[str, tuple[str, str, float]] = {}

    for entry in entries:
        if entry.last_status == STATUS_DEAD or is_entry_parked(entry, parked_ids):
            continue
        q_info = _inspect_cached_quota(quota_cache.get(entry.id), now, ttl_seconds=300)
        if q_info["quota_exhausted"] and isinstance(q_info["exhausted_remaining"], int) and q_info["exhausted_remaining"] > 0:
            target_reset_ts = now + q_info["exhausted_remaining"]
            existing_reset_ts = _parse_timestamp_seconds(entry.last_error_reset_at)
            if (
                entry.last_status == STATUS_EXHAUSTED
                and existing_reset_ts is not None
                and abs(existing_reset_ts - target_reset_ts) <= 15.0
            ):
                continue
            win_label = q_info["exhausted_window"] or "quota"
            benches[entry.id] = (PROACTIVE_QUOTA_REASON, f"{PROACTIVE_QUOTA_MSG_PREFIX}{win_label})", target_reset_ts)
        elif not q_info["quota_exhausted"] and _is_proactive_quota_bench(entry):
            if pool.reset_status(entry.id) is not None:
                changed = True

    if _persist_benched_entries(benches):
        changed = True
    return changed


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


def _build_chat_model_status(accounts: list[dict[str, Any]]) -> dict[str, Any]:
    from .virtual_providers import resolve_available_codex_models

    try:
        cfg = load_config() or {}
    except Exception:
        cfg = {}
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
    using_seat = cur_provider in all_seat_to_label
    seat_paused = bool(using_seat and cur_provider not in active_seat_to_label)
    candidate_models = resolve_available_codex_models()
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
    }


def _auto_demote_exhausted_leader(quota_cache: dict[str, Any]) -> bool:
    """When #1 is confirmed 100% quota-exhausted and another account has remaining quota, promote the healthiest account to #1."""
    pool = load_pool(CODEX_PROVIDER_ID)
    entries = pool.entries()
    if len(entries) <= 1:
        return False
    with _STATE_LOCK:
        parked_ids = set(load_plugin_state().get("parked_ids") or [])
    now = time.time()
    unparked = [e for e in entries if not is_entry_parked(e, parked_ids) and e.last_status != STATUS_DEAD]
    if len(unparked) <= 1:
        return False
    leader = unparked[0]
    leader_status, _, _ = _entry_effective_status(
        leader,
        parked_ids,
        now,
        cached_q=quota_cache.get(leader.id),
        sole_credential=False,
    )
    if leader_status not in {"quota_exhausted", "exhausted"}:
        return False
    healthy_candidates = [
        e
        for e in unparked[1:]
        if _entry_effective_status(
            e,
            parked_ids,
            now,
            cached_q=quota_cache.get(e.id),
            sole_credential=False,
        )[0]
        == "ok"
    ]
    if not healthy_candidates:
        return False
    winner = min(healthy_candidates, key=lambda c: _usage_score(c, quota_cache))
    return pool.move_entry(winner.id, 0) is not None


def refresh_quotas(*, entry_id: str | None = None, force: bool = False) -> dict[str, Any]:
    settings = read_plugin_settings()
    ttl_seconds = max(60, int(settings["quota_refresh_minutes"]) * 60)
    pool = load_pool(CODEX_PROVIDER_ID)
    entries = pool.entries()

    with _STATE_LOCK:
        state = load_plugin_state()
        quota_cache = dict(state.get("quota_cache") or {})

    now = time.time()
    updated_count = 0
    errors: dict[str, str] = {}

    for entry in entries:
        if entry_id and entry.id != entry_id:
            continue
        if entry.last_status == STATUS_DEAD:
            continue
        cached = quota_cache.get(entry.id)
        if not force and isinstance(cached, dict):
            q_info = _inspect_cached_quota(cached, now, ttl_seconds)
            if not q_info["is_stale"]:
                continue
        res = _fetch_single_entry_quota(pool, entry)
        if res["ok"]:
            quota_cache[entry.id] = res["data"]
            updated_count += 1
        else:
            errors[entry.id] = res["error"]
            prev = quota_cache.get(entry.id) if isinstance(quota_cache.get(entry.id), dict) else {}
            quota_cache[entry.id] = {
                **prev,
                "last_error": res["error"],
                "last_attempt_at": now,
            }

    with _STATE_LOCK:
        latest = load_plugin_state()
        merged_cache = dict(latest.get("quota_cache") or {})
        merged_cache.update(quota_cache)
        latest["quota_cache"] = merged_cache
        save_plugin_state(latest)

    benches_changed = _sync_proactive_quota_benches(merged_cache)
    leader_rotated = _auto_demote_exhausted_leader(merged_cache)
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    if updated_count > 0 or benches_changed or leader_rotated or force:
        notify_state_updated("quota")
    return {
        "ok": True,
        "data": {
            "updated": updated_count,
            "benches_changed": benches_changed,
            "leader_rotated": leader_rotated,
            "errors": errors,
        },
    }


def get_pool_overview(*, refresh_quota: bool = False, force_quota: bool = False) -> dict[str, Any]:
    if refresh_quota:
        refresh_quotas(force=force_quota)

    pool = load_pool(CODEX_PROVIDER_ID)
    entries = pool.entries()
    strategy = get_pool_strategy(CODEX_PROVIDER_ID) or STRATEGY_FILL_FIRST
    settings = read_plugin_settings()
    expose_seats = bool(settings.get("expose_account_providers", True))
    ttl_seconds = max(60, int(settings.get("quota_refresh_minutes", 5)) * 60)

    with _STATE_LOCK:
        state = load_plugin_state()
        seat_slugs, state_changed = _ensure_seat_map(entries, state)
        if state_changed:
            save_plugin_state(state)

    parked_ids = set(state.get("parked_ids") or [])
    overrides = state.get("label_overrides") or {}
    quota_cache = state.get("quota_cache") or {}
    now = time.time()

    if any(
        _is_proactive_quota_bench(e) and not _inspect_cached_quota(quota_cache.get(e.id), now, ttl_seconds)["quota_exhausted"]
        for e in entries
    ):
        _sync_proactive_quota_benches(quota_cache)
        pool = load_pool(CODEX_PROVIDER_ID)
        entries = pool.entries()

    accounts: list[dict[str, Any]] = []
    healthy_count = 0
    any_quota_stale = False
    sole_cred = len(entries) == 1
    for idx, entry in enumerate(entries):
        identity = extract_account_identity(entry.access_token)
        cached_q = quota_cache.get(entry.id) if isinstance(quota_cache.get(entry.id), dict) else {}
        q_info = _inspect_cached_quota(cached_q, now, ttl_seconds)
        if entry.last_status != STATUS_DEAD and q_info["is_stale"]:
            any_quota_stale = True
        eff_status, cooldown_remaining, status_detail = _entry_effective_status(
            entry,
            parked_ids,
            now,
            cached_q=cached_q,
            sole_credential=sole_cred,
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
            "status_detail": status_detail,
            "cooldown_remaining_seconds": cooldown_remaining,
            "last_error_code": None if _is_proactive_quota_bench(entry) else entry.last_error_code,
            "last_error_reason": (
                None if (eff_status == "parked" or _is_proactive_quota_bench(entry)) else entry.last_error_reason
            ),
            "last_error_message": (
                None if (eff_status == "parked" or _is_proactive_quota_bench(entry)) else entry.last_error_message
            ),
            "request_count": entry.request_count,
            "last_refresh": entry.last_refresh,
            "token_expiring": identity.is_expiring(120),
            "virtual_provider_id": seat_id if seat_active else None,
            "assigned_seat_id": seat_id or None,
            "quota": {
                "fetched_at": cached_q.get("fetched_at"),
                "session_used_pct": session_pct,
                "session_reset_at": None if q_info["session_reset_passed"] else cached_q.get("session_reset_at"),
                "weekly_used_pct": weekly_pct,
                "weekly_reset_at": None if q_info["weekly_reset_passed"] else cached_q.get("weekly_reset_at"),
                "banked_resets": banked_resets,
                "details": _clean_usage_details(cached_q.get("details")),
                "extra_windows": cached_q.get("extra_windows") or [],
                "last_error": cached_q.get("last_error"),
            },
        })

    from .oauth_flow import OAUTH_MANAGER

    return {
        "provider": CODEX_PROVIDER_ID,
        "strategy": strategy,
        "supported_strategies": sorted(SUPPORTED_POOL_STRATEGIES),
        "settings": settings,
        "quota_stale": any_quota_stale,
        "chat_model": _build_chat_model_status(accounts),
        "summary": {
            "total": len(accounts),
            "healthy": healthy_count,
            "parked": sum(1 for a in accounts if a["status"] == "parked"),
            "quota_exhausted": sum(1 for a in accounts if a["status"] == "quota_exhausted"),
            "exhausted": sum(1 for a in accounts if a["status"] == "exhausted"),
            "dead": sum(1 for a in accounts if a["status"] == "dead"),
            "active_account_label": next((a["label"] for a in accounts if a["status"] == "ok"), None),
        },
        "accounts": accounts,
        "active_oauth_sessions": OAUTH_MANAGER.active_sessions(),
    }


def _resolve_pool_target(target: str) -> tuple[Any, int | None, PooledCredential | None, str | None]:
    pool = load_pool(CODEX_PROVIDER_ID)
    idx, entry, err = pool.resolve_target(target)
    if entry is not None:
        return pool, idx, entry, None
    with _STATE_LOCK:
        overrides = load_plugin_state().get("label_overrides") or {}
    clean = str(target or "").strip().lower()
    for i, candidate in enumerate(pool.entries(), start=1):
        identity = extract_account_identity(candidate.access_token)
        resolved = resolve_display_label(candidate.label, overrides.get(candidate.id), identity, fallback_index=i)
        if resolved.strip().lower() == clean or (identity.email and identity.email.lower() == clean):
            return pool, i, candidate, None
    return pool, None, None, err or f"No Codex account matching '{target}'."


def promote_account(target: str, priority: int = 0) -> dict[str, Any]:
    pool, idx, entry, err = _resolve_pool_target(target)
    if entry is None:
        return {"ok": False, "error": err or "Account not found."}
    if entry.last_status == STATUS_DEAD:
        return {"ok": False, "error": "Cannot promote a disconnected account; re-authenticate it first."}

    with _STATE_LOCK:
        state = load_plugin_state()
        overrides = state.get("label_overrides") or {}
        quota_cache = state.get("quota_cache") or {}
        parked = set(state.get("parked_ids") or [])
        was_parked = is_entry_parked(entry, parked)
        if priority == 0 and was_parked:
            parked.discard(entry.id)
            state["parked_ids"] = sorted(parked)
            save_plugin_state(state)

    if priority == 0 and was_parked and entry.last_status != STATUS_DEAD:
        pool.reset_status(entry.id)
        _sync_proactive_quota_benches(quota_cache)
        pool = load_pool(CODEX_PROVIDER_ID)

    moved = pool.move_entry(entry.id, max(0, int(priority)))
    if moved is None:
        return {"ok": False, "error": "Failed to move account in credential pool."}

    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("priority")
    identity = extract_account_identity(moved.access_token)
    display_label = resolve_display_label(moved.label, overrides.get(moved.id), identity, fallback_index=idx or 1)
    return {"ok": True, "data": {"id": moved.id, "priority": moved.priority, "label": display_label}}


def park_account(target: str) -> dict[str, Any]:
    pool, _idx, entry, err = _resolve_pool_target(target)
    if entry is None:
        return {"ok": False, "error": err or "Account not found."}
    if entry.last_status == STATUS_DEAD:
        return {
            "ok": False,
            "error": "Account requires re-authentication and is already excluded from rotation.",
        }

    with _STATE_LOCK:
        state = load_plugin_state()
        parked = set(state.get("parked_ids") or [])
        parked.add(entry.id)
        state["parked_ids"] = sorted(parked)
        save_plugin_state(state)

    _persist_benched_entries({
        entry.id: (PARKED_REASON, "Parked via Codex Multi-Account", time.time() + PARK_DURATION_SECONDS),
    })
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("park")
    return {"ok": True, "data": {"id": entry.id, "status": "parked"}}


def unpark_account(target: str) -> dict[str, Any]:
    pool, _idx, entry, err = _resolve_pool_target(target)
    if entry is None:
        return {"ok": False, "error": err or "Account not found."}

    with _STATE_LOCK:
        state = load_plugin_state()
        parked = set(state.get("parked_ids") or [])
        parked.discard(entry.id)
        state["parked_ids"] = sorted(parked)
        quota_cache = state.get("quota_cache") or {}
        save_plugin_state(state)

    if entry.last_status != STATUS_DEAD:
        pool.reset_status(entry.id)
        _sync_proactive_quota_benches(quota_cache)

    reloaded_entries = load_pool(CODEX_PROVIDER_ID).entries()
    reloaded = next((e for e in reloaded_entries if e.id == entry.id), entry)
    next_status, _rem, _detail = _entry_effective_status(
        reloaded,
        parked,
        time.time(),
        cached_q=quota_cache.get(entry.id),
        sole_credential=len(reloaded_entries) == 1,
    )
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("unpark")
    return {"ok": True, "data": {"id": entry.id, "status": next_status}}


def reset_account_cooldown(target: str | None = None) -> dict[str, Any]:
    pool = load_pool(CODEX_PROVIDER_ID)
    with _STATE_LOCK:
        state = load_plugin_state()
        parked_ids = set(state.get("parked_ids") or [])
        quota_cache = state.get("quota_cache") or {}

    if target:
        pool, _idx, entry, err = _resolve_pool_target(target)
        if entry is None:
            return {"ok": False, "error": err or "Account not found."}
        if is_entry_parked(entry, parked_ids):
            return unpark_account(entry.id)
        if entry.last_status == STATUS_DEAD:
            return {
                "ok": False,
                "error": "Account requires re-authentication; cooldown reset cannot revive a revoked token.",
            }
        cleared = pool.reset_status(entry.id)
        if cleared is None:
            return {"ok": False, "error": "Account could not be reset."}
        _sync_proactive_quota_benches(quota_cache)
        from .virtual_providers import sync_virtual_providers

        sync_virtual_providers()
        notify_state_updated("reset")
        return {"ok": True, "data": {"cleared": 1, "id": cleared.id}}

    cleared_count = 0
    for entry in pool.entries():
        if is_entry_parked(entry, parked_ids) or entry.last_status == STATUS_DEAD:
            continue
        if entry.last_status == STATUS_EXHAUSTED or entry.model_cooldowns:
            if pool.reset_status(entry.id) is not None:
                cleared_count += 1
    _sync_proactive_quota_benches(quota_cache)
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("reset")
    return {"ok": True, "data": {"cleared": cleared_count}}


def redeem_account_reset(target: str, *, force: bool = False) -> dict[str, Any]:
    """Redeem one banked OpenAI rate-limit reset credit for a specific pooled Codex account."""
    pool, idx, entry, err = _resolve_pool_target(target)
    if entry is None:
        return {"ok": False, "error": err or "Account not found."}
    if entry.last_status == STATUS_DEAD:
        return {"ok": False, "error": "Account requires re-authentication before redeeming a banked reset."}

    live_entry, token = _prepare_entry_token(pool, entry)
    if not token:
        return {"ok": False, "error": "Account is missing an OAuth access token."}
    base_url = (live_entry.runtime_base_url or live_entry.base_url or CODEX_DEFAULT_BASE_URL).strip()

    with _STATE_LOCK:
        state = load_plugin_state()
        overrides = state.get("label_overrides") or {}
        parked_ids = set(state.get("parked_ids") or [])

    identity = extract_account_identity(token)
    display_label = resolve_display_label(entry.label, overrides.get(entry.id), identity, fallback_index=idx or 1)
    result = redeem_codex_reset_credit(base_url=base_url, api_key=token, force=bool(force))

    if not result.redeemed:
        return {
            "ok": False,
            "error": result.message,
            "code": result.status,
            "available_count": result.available_count,
        }

    if not is_entry_parked(entry, parked_ids) and entry.last_status != STATUS_DEAD:
        pool.reset_status(entry.id)
    refresh_quotas(entry_id=entry.id, force=True)
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("redeem_reset")
    return {
        "ok": True,
        "data": {
            "id": entry.id,
            "label": display_label,
            "status": result.status,
            "message": result.message,
            "available_count": result.available_count,
            "windows_reset": result.windows_reset,
        },
    }


def rename_account(target: str, new_label: str) -> dict[str, Any]:
    clean_label = truncate_codepoints(normalize_nfc(new_label), 40)
    if not clean_label:
        return {"ok": False, "error": "Account label cannot be empty."}

    pool, _idx, entry, err = _resolve_pool_target(target)
    if entry is None:
        return {"ok": False, "error": err or "Account not found."}

    entries = pool.entries()
    token_bases = {e.id: (e.access_token, e.refresh_token) for e in entries}
    updated_entries = [
        replace(e, label=clean_label) if (e.id == entry.id and e.source != "device_code") else e for e in entries
    ]
    if entry.source != "device_code":
        persist_pool_entries(
            CODEX_PROVIDER_ID,
            [e.to_dict() for e in updated_entries],
            token_bases=token_bases,
            preserve_disk_order=True,
        )

    with _STATE_LOCK:
        state = load_plugin_state()
        overrides = dict(state.get("label_overrides") or {})
        overrides[entry.id] = clean_label
        state["label_overrides"] = overrides
        seat_slugs = dict(state.get("seat_slugs") or {})
        seat_slugs.pop(entry.id, None)
        state["seat_slugs"] = seat_slugs
        _ensure_seat_map(updated_entries, state)
        save_plugin_state(state)

    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("rename")
    return {"ok": True, "data": {"id": entry.id, "label": clean_label}}


def remove_account(target: str) -> dict[str, Any]:
    pool, idx, entry, err = _resolve_pool_target(target)
    if entry is None or idx is None:
        return {"ok": False, "error": err or "Account not found."}
    if entry.source == "device_code":
        return {
            "ok": False,
            "error": (
                "This is Hermes's primary connected account from Settings > Providers > Accounts. "
                "Click 'Park' here to exclude it from rotation without disconnecting, or remove it in Settings > Providers > Accounts."
            ),
        }

    removed = pool.remove_index(idx)
    if removed is None:
        return {"ok": False, "error": "Could not remove account from credential pool."}

    with _STATE_LOCK:
        state = load_plugin_state()
        parked = set(state.get("parked_ids") or [])
        parked.discard(removed.id)
        state["parked_ids"] = sorted(parked)
        removed_override = (state.get("label_overrides") or {}).pop(removed.id, None)
        (state.get("seat_slugs") or {}).pop(removed.id, None)
        (state.get("quota_cache") or {}).pop(removed.id, None)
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

    pool = load_pool(CODEX_PROVIDER_ID)
    entries = pool.entries()
    if len(entries) <= 1:
        return {"ok": True, "data": {"changed": False, "reason": "Pool has fewer than 2 accounts."}}

    with _STATE_LOCK:
        state = load_plugin_state()
    parked_ids = set(state.get("parked_ids") or [])
    quota_cache = state.get("quota_cache") or {}
    overrides = state.get("label_overrides") or {}
    now = time.time()

    healthy: list[PooledCredential] = [
        e
        for e in entries
        if _entry_effective_status(
            e,
            parked_ids,
            now,
            cached_q=quota_cache.get(e.id),
            sole_credential=False,
        )[0]
        == "ok"
    ]
    if not healthy:
        return {
            "ok": False,
            "error": "No healthy unparked Codex accounts with remaining quota are currently available.",
        }

    winner = min(healthy, key=lambda c: _usage_score(c, quota_cache))
    winner_idx = next((i for i, e in enumerate(entries, start=1) if e.id == winner.id), 1)
    winner_label = resolve_display_label(
        winner.label,
        overrides.get(winner.id),
        extract_account_identity(winner.access_token),
        fallback_index=winner_idx,
    )
    if winner.priority == 0:
        return {
            "ok": True,
            "data": {
                "changed": False,
                "id": winner.id,
                "label": winner_label,
                "message": f"'{winner_label}' is already at priority #1.",
            },
        }

    moved = pool.move_entry(winner.id, 0)
    if moved is None:
        return {"ok": False, "error": "Could not update pool priority."}
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("balance")
    return {
        "ok": True,
        "data": {
            "changed": True,
            "id": moved.id,
            "label": winner_label,
            "message": f"Promoted least-used account '{winner_label}' to priority #1.",
        },
    }


def activate_chat_model(*, provider: str = CODEX_PROVIDER_ID, model: str = "") -> dict[str, Any]:
    """Switch Hermes's main default chat model to the shared Codex pool or an active `codex-<seat>` virtual provider."""
    from .virtual_providers import resolve_available_codex_models, sync_virtual_providers

    active_seats = set(sync_virtual_providers())
    overview = get_pool_overview(refresh_quota=False)
    target_provider = str(provider or CODEX_PROVIDER_ID).strip().lower() or CODEX_PROVIDER_ID

    if target_provider != CODEX_PROVIDER_ID and target_provider not in active_seats:
        return {
            "ok": False,
            "error": f"Provider '{target_provider}' is not an active Codex pool or healthy virtual seat.",
        }
    if overview["summary"]["total"] == 0:
        return {"ok": False, "error": "Connect at least one ChatGPT / Codex account before activating."}
    if target_provider == CODEX_PROVIDER_ID and overview["summary"]["healthy"] == 0:
        return {
            "ok": False,
            "error": "No healthy ChatGPT / Codex account currently has remaining quota.",
        }

    candidate_models = resolve_available_codex_models()
    target_model = str(model or "").strip() or _recommended_codex_model(candidate_models)
    if "/" in target_model:
        return {
            "ok": False,
            "error": f"Model '{target_model}' is not a valid OpenAI Codex model slug.",
        }
    try:
        cfg = load_config()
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
        refresh_quotas(entry_id=str(account_id), force=True)
    from .virtual_providers import sync_virtual_providers

    sync_virtual_providers()
    notify_state_updated("oauth_completed")


def import_accounts_from_json(
    raw_payload: Any,
    *,
    label: str = "",
    target_entry_id: str = "",
) -> dict[str, Any]:
    """Import 1 or more Codex OAuth accounts from JSON, then refresh their quotas and sync virtual seats once."""
    from .oauth_flow import import_oauth_json_payload
    from .virtual_providers import sync_virtual_providers

    res = import_oauth_json_payload(raw_payload, default_label=label, target_entry_id=target_entry_id)
    if not res.get("ok"):
        return res
    info = res["data"]
    for eid in info.get("committed_ids") or ():
        refresh_quotas(entry_id=str(eid), force=True)
    sync_virtual_providers()
    notify_state_updated("json_import")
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
        broadcast_plugin_event(PLUGIN_ID, "updated", {"reason": reason, "ts": time.time()})
    except Exception:
        logger.debug("Could not broadcast codex-multi-account event", exc_info=True)
