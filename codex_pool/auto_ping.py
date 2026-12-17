"""Opt-in Gateway probes for idle Codex windows, scoped to a single pool credential."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from datetime import datetime

import httpx
from agent.credential_pool import STATUS_DEAD, load_pool, model_cooldown_until
from agent.secret_scope import (
    build_profile_secret_scope, current_secret_scope, is_multiplex_active, reset_secret_scope, set_secret_scope,
)
from hermes_constants import get_hermes_home

from . import CODEX_DEFAULT_BASE_URL, CODEX_PROVIDER_ID, SHARED_RUNTIME, service
from . import ping_schedule
from .ping_schedule import WINDOW
from .availability import account_status, borrowed_pool_root, inspect_quota, locked_pool, reserve_policy, timestamp, try_profile_lock
from .jwt_meta import codex_headers_for_token, extract_account_identity

AUTO_PREFERENCES = ("gpt-6-luna", "gpt-5.6-terra", "gpt-5.6-luna")
SAMPLE = 60
SAMPLE_GAP = 30
RETRY = 15 * 60
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_PING_SLOT: ContextVar[str] = ContextVar("codex_auto_ping_slot", default="?")
_STREAM_EVENTS = frozenset({
    "error", "response.failed", "response.incomplete", "response.cancelled", "response.completed",
    "invalid_json", "invalid_event", "missing_completion",
})
_ERROR_CODES = frozenset({
    "server_error", "rate_limit_exceeded", "insufficient_quota", "invalid_request_error", "authentication_error",
    "invalid_api_key", "permission_error", "model_not_found", "context_length_exceeded", "content_filter",
    "max_output_tokens", "timeout", "overloaded", "bad_gateway", "service_unavailable", "stream_error",
})
logger = logging.getLogger(__name__)


def _owner(entry):
    if not entry:
        return None
    identity = extract_account_identity(entry.runtime_api_key)
    if not identity.chatgpt_account_id or not identity.subject:
        return None
    home = os.path.normcase(str(get_hermes_home().resolve()))
    return hashlib.sha256(f"{home}\0{identity.principal_key}".encode()).hexdigest()


def read_configs(raw):
    valid = {}
    for key, cfg in raw.items():
        if not isinstance(cfg, dict) or cfg.get("mode") not in ("off", "reset", "schedule"):
            continue
        if cfg["mode"] == "schedule" and not ping_schedule.valid(cfg.get("schedule")):
            continue
        if not all(isinstance(cfg.get(k), str) and cfg[k] for k in ("owner", "revision")):
            continue
        if "generation" in cfg and not (isinstance(cfg["generation"], str) and cfg["generation"]):
            continue
        model = cfg.get("model", "")
        if not isinstance(model, str) or model.lower() == "auto":
            continue
        if cfg["mode"] != "off" and (cfg.get("consent") is not True or not _MODEL.fullmatch(model)):
            continue
        times = ("armed", "last", "next", "sample", "deadline", "last_slot", "skipped_slot", "slot")
        if any(type(cfg[k]) not in (int, float) or not timestamp(cfg[k]) for k in times if k in cfg):
            continue
        if cfg.get("verify") and not cfg.get("last"):
            continue
        if cfg.get("sample") and not {"deadline", "requests", "next"} <= cfg.keys():
            continue
        if not cfg.get("armed") or type(cfg.get("count", 0)) is not int or cfg.get("count", 0) < 0:
            continue
        if not all(isinstance(cfg.get(k, ""), str) for k in ("reason", "result", "day")):
            continue
        valid[key] = cfg
    return valid


def prune(entries, state):
    configs = state["auto_ping"]
    changed = False
    for entry in entries:
        if entry.id in configs and configs[entry.id]["owner"] != _owner(entry):
            del configs[entry.id]
            state["quota_cache"].pop(entry.id, None)
            changed = True
    return changed


def rearm(cfg, *, now=None):
    if cfg is None:
        return
    for key in ("sample", "deadline", "requests", "next", "reason", "verify", "slot"):
        cfg.pop(key, None)
    cfg.update(generation=uuid.uuid4().hex, armed=time.time() if now is None else now)
    if cfg["mode"] == "schedule":
        _queue_slot(cfg, cfg["armed"])
    elif cfg["mode"] == "reset":
        cfg["next"] = max(cfg["armed"], cfg.get("last", 0) + WINDOW)


def _queue_slot(cfg, now, *, skip=False):
    if skip and cfg.get("slot") != cfg.get("last_slot"):
        cfg["skipped_slot"] = cfg["slot"]
    slot = ping_schedule.target(cfg, now)
    _wait(cfg, cfg.get("reason", "scheduled"), slot - ping_schedule.PREFLIGHT)
    cfg["slot"] = slot


def pause(paused):
    with locked_pool():
        state = service.load_plugin_state()
        if state["pings_paused"] == paused:
            return {"ok": True}
        state["pings_paused"] = paused
        for cfg in state["auto_ping"].values():
            rearm(cfg)
        service.save_plugin_state(state)
    service.notify_state_updated("auto_ping")
    return {"ok": True}


def pool_info(state, *, exclude=None):
    configs = [cfg for key, cfg in state["auto_ping"].items() if key != exclude and cfg["mode"] != "off"]
    maximum = sum(cfg["schedule"]["count"] if cfg["mode"] == "schedule" else 5 for cfg in configs)
    return {"paused": state["pings_paused"], "configured": len(configs), "daily_max": maximum}


def _draft(current, mode, model, automatic, schedule, now):
    if (
        current.get("mode", "off") == mode and current.get("model", "") == model
        and current.get("auto_selected", False) is automatic and current.get("schedule") == schedule
    ):
        return current
    cfg = current.copy()
    if cfg.get("schedule") != schedule:
        cfg.pop("skipped_slot", None)
        # Older versions used last_slot for slots skipped during preflight.
        if cfg.get("last_slot", 0) > cfg.get("last", 0):
            cfg.pop("last_slot", None)
    cfg.update(mode=mode, model=model, auto_selected=automatic, consent=mode != "off")
    if schedule:
        cfg["schedule"] = schedule
    else:
        cfg.pop("schedule", None)
    rearm(cfg, now=now)
    cfg["revision"] = cfg["generation"]
    return cfg


def preview(key, schedule, *, model=None, expected_model=None):
    if not ping_schedule.valid(schedule):
        return {"ok": False, "error": "schedule"}
    state = service.load_plugin_state()
    maximum = pool_info(state, exclude=key)["daily_max"]
    now = time.time()
    current = state["auto_ping"].get(key, {})
    automatic = current.get("auto_selected", False) if model is None else model == "auto"
    resolved = current.get("model", "") if model is None else model
    if model == "auto":
        if not expected_model or not _MODEL.fullmatch(expected_model):
            return {"ok": False, "error": "catalog"}
        resolved = expected_model
    cfg = _draft(current, "schedule", resolved, automatic, schedule, now)
    times = ping_schedule.upcoming(schedule, now)
    slot = ping_schedule.target(cfg, now)
    earliest = ping_schedule.earliest(cfg, max(now, slot))
    reason = None
    if state["pings_paused"]:
        earliest, reason = None, "paused"
    elif ping_schedule.earliest(cfg, times[0]) > times[0]:
        reason = "interval"
    elif slot > times[0]:
        reason = "skipped"
    elif slot < times[0]:
        reason = "current"
    return {"ok": True, "data": {
        "times": times, "earliest": earliest, "reason": reason, "daily_max": maximum + schedule["count"],
        "refresh_at": min(times[0], slot + ping_schedule.grace_seconds(schedule)),
    }}


def _today(cfg, now):
    return cfg.get("count", 0) if cfg.get("day") == datetime.fromtimestamp(now).date().isoformat() else 0


def describe(state, entry, now):
    cfg = state["auto_ping"].get(entry.id, {})
    public = {k: cfg[k] for k in ("model", "last", "next", "reason", "result", "confirmed", "schedule", "slot") if k in cfg}
    public.update(revision=cfg.get("revision", ""), mode=cfg.get("mode", "off"), today=_today(cfg, now), auto_selected=cfg.get("auto_selected") is True)
    if public["mode"] != "off":
        reason = "paused" if state["pings_paused"] else _blocked(entry, state, now, cfg["model"])
        if reason:
            public.update(reason=reason, next=None)
    return public


def _entry(pool, key):
    return next((e for e in pool.entries() if e.id == key), None)


def _blocked(entry, state, now, model=None):
    from .oauth_flow import OAUTH_MANAGER

    if borrowed_pool_root(CODEX_PROVIDER_ID) is not None:
        return "borrowed"
    if not _owner(entry) or entry.last_status == STATUS_DEAD:
        return "reconnect"
    if service.is_entry_parked(entry, set(state["parked_ids"])):
        return "parked"
    if (entry.runtime_base_url or CODEX_DEFAULT_BASE_URL).rstrip("/") != CODEX_DEFAULT_BASE_URL:
        return "endpoint"
    if OAUTH_MANAGER.active_sessions():
        return "login"
    if service._redemption_pending(state, now, ping_entry_id=entry.id):
        return "reset_pending"
    if model and model_cooldown_until(entry, model):
        return "restricted"
    reserve, reserve_unknown = service._read_reserve_policy_strict()
    status, _, _ = account_status(
        entry, set(), now, cached_q=state["quota_cache"].get(entry.id),
        reserve=reserve, preserve_existing_reserve=reserve_unknown,
    )
    if status == "dead":
        return "reconnect"
    if status == "exhausted" or state["runtime_until"].get(entry.id, 0) > now:
        return "cooldown"
    return None


def _prepared_token(pool, entry):
    owner = _owner(entry)
    current, token = service._prepare_entry_token(pool, entry)
    if current.id != entry.id or _owner(current) != owner or extract_account_identity(token).is_expiring(30):
        return None
    return token


class _CatalogFetchError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def live_models(token):
    from .virtual_providers import _fetch_live_codex_models_result

    models, error = _fetch_live_codex_models_result(token, CODEX_DEFAULT_BASE_URL, verified_only=True)
    if models is None:
        raise _CatalogFetchError(error or "catalog")
    return models


def catalog(key):
    pool = load_pool(CODEX_PROVIDER_ID)
    entry = _entry(pool, key)
    reason = _blocked(entry, service.load_plugin_state(), time.time())
    if reason:
        return {"ok": False, "error": reason}
    token = _prepared_token(pool, entry)
    current = _entry(load_pool(CODEX_PROVIDER_ID), key)
    reason = _blocked(current, service.load_plugin_state(), time.time())
    if reason or not token or current.runtime_api_key != token:
        return {"ok": False, "error": reason or "reconnect"}
    try:
        fetched = live_models(token)
    except _CatalogFetchError as exc:
        return {"ok": False, "error": exc.code}
    models = [
        m for m in fetched
        if _MODEL.fullmatch(m) and m.lower() != "auto" and not model_cooldown_until(current, m)
    ]
    if not models:
        return {"ok": False, "error": "catalog"}
    suggested = next((m for m in AUTO_PREFERENCES if m in models), models[0])
    return {"ok": True, "data": {"models": models, "suggested_model": suggested}}


def configure(key, *, mode, model="", expected_model=None, expected_revision=None, consent=None, schedule=None):
    if mode == "schedule":
        if not ping_schedule.valid(schedule):
            return {"ok": False, "error": "schedule"}
    elif mode not in ("off", "reset") or schedule is not None:
        return {"ok": False, "error": "mode"}
    expected = _owner(_entry(load_pool(CODEX_PROVIDER_ID), key))
    automatic = mode != "off" and model == "auto"
    if mode != "off":
        if consent is not None and consent is not True:
            return {"ok": False, "error": "consent"}
        if not isinstance(model, str) or not _MODEL.fullmatch(model):
            return {"ok": False, "error": "catalog"}
        verified = catalog(key)
        if not verified["ok"]:
            return verified
        if automatic:
            model = verified["data"]["suggested_model"]
            if expected_model is not None and model != expected_model:
                return {"ok": False, "error": "catalog_changed"}
        if model not in verified["data"]["models"]:
            return {"ok": False, "error": "catalog"}
    else:
        model = ""
    with locked_pool():
        state = service.load_plugin_state()
        entries = load_pool(CODEX_PROVIDER_ID).entries()
        pruned = prune(entries, state)
        entry = next((e for e in entries if e.id == key), None)
        if not expected or _owner(entry) != expected:
            return {"ok": False, "error": "reconnect"}
        if mode != "off":
            reason = _blocked(entry, state, time.time(), model)
            if reason:
                return {"ok": False, "error": reason}
        current = state["auto_ping"].get(key, {})
        cfg = _draft(current, mode, model, automatic, schedule, time.time())
        if cfg is current:
            if pruned:
                service.save_plugin_state(state)
            return {"ok": True}
        if expected_revision is not None and expected_revision != current.get("revision", ""):
            return {"ok": False, "error": "ping_changed"}
        cfg["owner"] = expected
        state["auto_ping"][key] = cfg
        service.save_plugin_state(state)
    service.notify_state_updated("auto_ping")
    return {"ok": True}


def _tag(value, allowed):
    if not value:
        return "none"
    return value if isinstance(value, str) and value in allowed else "other"


def _error_code(event):
    response = event.get("response")
    errors = [event.get("error")]
    if isinstance(response, dict):
        errors.append(response.get("error"))
    for error in errors:
        if isinstance(error, dict):
            return error.get("code") or error.get("type")
    details = response.get("incomplete_details") if isinstance(response, dict) else None
    return details.get("reason") if isinstance(details, dict) else None


def _parse_stream(lines):
    """Return the outcome with allowlisted event and error tags that are safe to log."""
    completed = False
    for line in lines:
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            break
        try:
            event = json.loads(payload)
        except ValueError:
            return "unknown", "invalid_json", "none"
        if not isinstance(event, dict):
            return "unknown", "invalid_event", "none"
        kind = event.get("type")
        if event.get("error") or kind in ("error", "response.failed", "response.incomplete", "response.cancelled"):
            return "failed", _tag(kind or "error", _STREAM_EVENTS), _tag(_error_code(event), _ERROR_CODES)
        if kind == "response.completed":
            response = event.get("response")
            if not isinstance(response, dict) or response.get("status") != "completed" or response.get("error"):
                return "unknown", "response.completed", _tag(_error_code(event), _ERROR_CODES)
            completed = True
    if completed:
        return "answered", "response.completed", "none"
    return "unknown", "missing_completion", "none"


def stream_result(lines):
    return _parse_stream(lines)[0]


def _elapsed_ms(started):
    return int((time.monotonic() - started) * 1000)


def send_ping(token, model):
    headers = {
        "Authorization": f"Bearer {token}", "Accept": "text/event-stream",
        **codex_headers_for_token(token),
    }
    body = {
        "model": model, "store": False, "stream": True, "instructions": "Reply with OK.",
        "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}],
    }
    started = time.monotonic()
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        with client.stream("POST", f"{CODEX_DEFAULT_BASE_URL}/responses", headers=headers, json=body) as response:
            status = response.status_code
            if status != 200:
                result = "limited" if status == 429 else "failed"
                logger.warning(
                    "Auto-ping %s slot=%s stage=http http=%s elapsed_ms=%d", result, _PING_SLOT.get(), status, _elapsed_ms(started),
                )
                return result
            outcome, event, code = _parse_stream(response.iter_lines())
            if outcome != "answered":
                logger.warning(
                    "Auto-ping %s slot=%s stage=sse http=200 event=%s code=%s elapsed_ms=%d",
                    outcome, _PING_SLOT.get(), event, code, _elapsed_ms(started),
                )
            return outcome


def _wait(cfg, reason, until):
    for name in ("sample", "deadline", "requests"):
        cfg.pop(name, None)
    cfg.update(reason=reason, next=until)


def _hits_weekly_reserve(weekly_used, reserve):
    if weekly_used is None:
        return False
    weekly_floor = (reserve or {}).get("weekly")
    return weekly_used >= 100 or (
        type(weekly_floor) is int and 1 <= weekly_floor <= 99 and float(weekly_used) >= (100 - weekly_floor)
    )


def _weekly_window_unblocked(cfg, quota, now, reserve):
    fetched = quota.get("fetched_at", 0)
    weekly = timestamp(quota.get("weekly_reset_at"))
    return bool(
        not quota.get("last_error")
        and quota.get("session_applicable") is True
        and quota.get("weekly_applicable") is True
        and fetched >= cfg["armed"]
        and fetched > quota.get("invalidated_at", 0)
        and weekly
        and weekly > now
        and not _hits_weekly_reserve(quota.get("weekly_used_pct"), reserve)
    )


def _classify_quota(cfg, quota, now, reserve=None):
    fetched = quota.get("fetched_at", 0)
    deadline = timestamp(quota.get("session_reset_at"))
    weekly = timestamp(quota.get("weekly_reset_at"))
    if (
        quota.get("session_applicable") is not True or quota.get("weekly_applicable") is not True
        or not deadline or not weekly or fetched < cfg["armed"]
        or quota.get("session_used_pct") is None or quota.get("weekly_used_pct") is None
        or inspect_quota(quota, now, SAMPLE)["uncertain"] or fetched <= quota.get("invalidated_at", 0)
    ):
        return "quota", None
    if _hits_weekly_reserve(quota["weekly_used_pct"], reserve):
        return "weekly", weekly
    if quota["session_used_pct"] or abs(deadline - fetched - WINDOW) > 30:
        return "active", deadline
    return "idle", deadline


def _observe(entry, cfg, quota, now):
    kind, deadline = _classify_quota(cfg, quota, now, reserve=reserve_policy(service.read_plugin_settings()))
    fetched = quota.get("fetched_at", 0)
    if kind == "quota":
        _wait(cfg, "quota", now + RETRY)
    elif kind != "idle":
        _wait(cfg, kind, deadline)
    elif "sample" not in cfg or fetched - cfg["sample"] > 3 * SAMPLE or entry.request_count != cfg.get("requests"):
        cfg.update(sample=fetched, deadline=deadline, requests=entry.request_count, reason="baseline", next=fetched + SAMPLE)
    elif fetched - cfg["sample"] < SAMPLE_GAP or deadline - cfg.get("deadline", deadline) < SAMPLE_GAP:
        _wait(cfg, "active", min(deadline, now + RETRY))
    else:
        return True
    return False


def _snapshot(key, revision):
    state = service.load_plugin_state()
    cfg = state["auto_ping"].get(key)
    if state["pings_paused"] or not cfg or cfg.get("generation", cfg["revision"]) != revision or cfg["mode"] == "off":
        return None
    pool = load_pool(CODEX_PROVIDER_ID)
    entry = _entry(pool, key)
    if _owner(entry) != cfg["owner"]:
        return None
    return state, cfg, pool, entry


def _slot_number(key):
    ids = [entry.id for entry in load_pool(CODEX_PROVIDER_ID).entries()]
    return ids.index(key) + 1 if key in ids else None


def _record(state, key, kind):
    slot = _slot_number(key)
    if slot:
        service._record_event(state, "ping_" + kind, slot)


def _matches_attempt(cfg, entry, quota):
    sent = cfg.get("last")
    deadline = timestamp(quota.get("session_reset_at"))
    return bool(
        sent and cfg.get("result") == "answered" and not cfg.get("confirmed")
        and entry.request_count == cfg.get("sent_requests") and cfg["owner"] == _owner(entry)
        and quota.get("session_applicable") is True and quota.get("session_used_pct") is not None
        and not quota.get("last_error") and quota.get("invalidated_at", 0) < sent
        and quota.get("started_at", 0) > sent and sent < quota.get("fetched_at", 0) <= time.time()
        and deadline and deadline > time.time() and abs(deadline - sent - WINDOW) <= 30
    )


def confirm_from_usage(state, entry, previous, quota):
    cfg = state["auto_ping"].get(entry.id)
    if not cfg or not _matches_attempt(cfg, entry, quota):
        return
    # Tiny requests can still show 0% used. Idle deadlines slide with time, active ones stay fixed.
    if quota["session_used_pct"] == 0 and not (
        _matches_attempt(cfg, entry, previous)
        and quota["fetched_at"] - previous["fetched_at"] >= 30
        and abs(timestamp(quota["session_reset_at"]) - timestamp(previous["session_reset_at"])) <= 2
    ):
        return
    cfg["confirmed"] = True
    _record(state, entry.id, "confirmed")


def _reconcile_wait(state, entry, quota, now, *, reserve=None):
    """Pull a forecast wait (weekly or active) forward when fresh quota shows the window recovered sooner."""
    cfg = state["auto_ping"].get(entry.id)
    if (
        not cfg or state["pings_paused"] or cfg["mode"] != "reset" or cfg.get("verify")
        or cfg.get("reason") not in ("weekly", "active") or cfg["owner"] != _owner(entry)
        or entry.id in state["parked_ids"] or cfg.get("next", 0) <= now
    ):
        return False
    active_reserve = reserve_policy(service.read_plugin_settings()) if reserve is None else reserve
    kind, deadline = _classify_quota(cfg, quota, now, reserve=active_reserve)
    stale_weekly_relieved = (
        kind == "quota"
        and reserve is not None
        and cfg.get("reason") == "weekly"
        and _weekly_window_unblocked(cfg, quota, now, active_reserve)
    )
    if kind == "quota" and not stale_weekly_relieved:
        return False
    interval = cfg.get("last", 0) + WINDOW
    receipt = state.get("redemption") or {}
    pending = receipt["at"] + 120 if receipt and service._redemption_pending(state, now, ping_entry_id=entry.id) else 0
    candidate = now if kind in ("idle", "quota") else deadline
    due = max(interval, pending, min(cfg["next"], candidate))
    if due >= cfg["next"]:
        return False
    cfg["next"] = due
    if due > now and due in (interval, pending) and (kind == "idle" or stale_weekly_relieved or due > deadline):
        cfg["reason"] = "interval" if due == interval else "reset_pending"
    elif kind == "idle":
        cfg.pop("reason", None)
    else:
        cfg["reason"] = kind
    return True


def on_settings_change(state, entries, reserve):
    now = time.time()
    changed = False
    for entry in entries:
        changed |= _reconcile_wait(state, entry, state["quota_cache"].get(entry.id, {}), now, reserve=reserve)
    return changed


def on_usage(state, entry, previous, quota):
    confirm_from_usage(state, entry, previous, quota)
    _reconcile_wait(state, entry, quota, time.time())


def _check_window(entry, cfg, quota, now, token):
    scheduled = cfg["mode"] == "schedule"
    if cfg.get("verify"):
        if cfg["verify"] is True and _matches_attempt(cfg, entry, quota) and quota["session_used_pct"] == 0:
            cfg.update(verify="second", next=now + SAMPLE)
            return
        cfg.pop("verify")
        _wait(cfg, "interval", cfg["last"] + WINDOW)
    elif not scheduled and now < cfg.get("last", 0) + WINDOW:
        _wait(cfg, "interval", cfg["last"] + WINDOW)
    elif _observe(entry, cfg, quota, now):
        if scheduled:
            earliest = ping_schedule.earliest(cfg, cfg["slot"])
            if now < earliest:
                cfg["next"] = earliest
                return
        return token, cfg["model"], entry.request_count, quota
    if scheduled:
        if cfg.get("sample"):
            check = max(ping_schedule.earliest(cfg, cfg["slot"]), cfg["sample"] + SAMPLE_GAP)
            if check < ping_schedule.slot_end(cfg):
                cfg["next"] = check
                return
        elif cfg.get("reason") == "active" and now < cfg["next"]:
            check = max(cfg["slot"], cfg["next"])
            if check + SAMPLE_GAP < ping_schedule.slot_end(cfg):
                cfg["next"] = check
                return
        _queue_slot(cfg, now, skip=True)


def _check(key, revision, running):
    snap = _snapshot(key, revision)
    if not snap:
        return
    state, cfg, pool, entry = snap
    now = time.time()
    if cfg.get("next", 0) > now:
        return
    if cfg["mode"] == "schedule" and not cfg.get("verify"):
        slot = ping_schedule.target(cfg, now)
        if cfg.get("slot") != slot or now < slot - ping_schedule.PREFLIGHT:
            with locked_pool():
                latest = _snapshot(key, revision)
                if latest:
                    _queue_slot(latest[1], now)
                    service.save_plugin_state(latest[0])
            return
    reason = _blocked(entry, state, now, cfg["model"])
    if reason in ("parked", "borrowed") or not running():
        return
    try:
        token = None if reason else _prepared_token(pool, entry)
    except Exception as exc:
        logger.warning("Auto-ping account preparation failed (%s)", type(exc).__name__)
        token, reason = None, "preparation_failed"
    if token and running():
        fresh = _snapshot(key, revision)
        if not fresh or fresh[3].runtime_api_key != token or _blocked(fresh[3], fresh[0], time.time(), cfg["model"]):
            return
        quota = fresh[0]["quota_cache"].get(key, {})
        expired = (timestamp(quota.get("session_reset_at")) or 0) <= now
        if expired or quota.get("fetched_at", 0) < max(now - 15, cfg["armed"], cfg.get("sample", 0) + SAMPLE_GAP):
            service.refresh_quotas(entry_id=key, force=True)
    with locked_pool():
        snap = _snapshot(key, revision)
        if not snap or not running():
            return
        state, cfg, _, entry = snap
        now = time.time()
        if cfg.get("next", 0) > now:
            return
        quota = state["quota_cache"].get(key, {})
        reason = reason or _blocked(entry, state, now, cfg["model"])
        scheduled = cfg["mode"] == "schedule"
        if scheduled and not cfg.get("verify") and cfg.get("slot") != ping_schedule.target(cfg, now):
            _queue_slot(cfg, now)
            service.save_plugin_state(state)
            return
        if reason or not token or entry.runtime_api_key != token:
            _wait(cfg, reason or "reconnect", now + RETRY)
            if scheduled and not cfg.get("verify"):
                _queue_slot(cfg, now, skip=True)
        else:
            candidate = cfg.copy()
            try:
                claim = _check_window(entry, candidate, quota, now, token)
            except Exception as exc:
                logger.warning("Auto-ping window check failed (%s)", type(exc).__name__)
                _wait(cfg, "preparation_failed", now + RETRY)
            else:
                if claim:
                    return claim
                state["auto_ping"][key] = candidate
        service.save_plugin_state(state)
    return None


def _dispatch(key, revision, token, model, requests, quota, running):
    # The worker holds the profile's leader lock from observation through dispatch.
    with locked_pool():
        snap = _snapshot(key, revision)
        if not snap:
            return
        state, cfg, _, entry = snap
        now = time.time()
        if cfg.get("next", 0) > now or cfg.get("verify") or not running():
            return
        if entry.runtime_api_key != token or _blocked(entry, state, now, model):
            return
        if cfg["mode"] == "schedule" and not ping_schedule.in_slot(cfg, now):
            return
        if entry.request_count != requests or quota != state["quota_cache"].get(key) or inspect_quota(quota, now, SAMPLE)["uncertain"]:
            _wait(cfg, "quota", now)
            service.save_plugin_state(state)
            return
        reserve, reserve_unknown = service._read_reserve_policy_strict()
        if reserve_unknown:
            _wait(cfg, "quota", now + RETRY)
            service.save_plugin_state(state)
            return
        kind, deadline = _classify_quota(cfg, quota, now, reserve=reserve)
        if kind != "idle":
            if kind == "quota":
                _wait(cfg, "quota", now)
            else:
                _wait(cfg, kind, deadline)
                if cfg["mode"] == "schedule":
                    _queue_slot(cfg, now, skip=True)
            service.save_plugin_state(state)
            return

        # A process exit after this write leaves an uncertain attempt, never an immediate retry.
        if cfg["mode"] == "schedule":
            cfg["last_slot"] = cfg["slot"]
        cfg.update(
            last=now, result="unknown", confirmed=False, verify=True, sent_requests=requests,
            count=_today(cfg, now) + 1, day=datetime.fromtimestamp(now).date().isoformat(),
        )
        _wait(cfg, "checking", now + SAMPLE)
        _record(state, key, "attempt")
        slot = _slot_number(key)
        service.save_plugin_state(state)
    binding = _PING_SLOT.set(str(slot or "?"))
    started = time.monotonic()
    try:
        result = send_ping(token, model)
    except Exception as exc:
        logger.warning(
            "Auto-ping response unavailable (%s) slot=%s stage=transport elapsed_ms=%d",
            type(exc).__name__, slot or "?", _elapsed_ms(started),
        )
        result = "unknown"
    finally:
        _PING_SLOT.reset(binding)
    with locked_pool():
        state = service.load_plugin_state()
        current = state["auto_ping"].get(key)
        if current and current["owner"] == cfg["owner"] and current.get("last") == now:
            current["result"] = result
            _record(state, key, result)
            service.save_plugin_state(state)
    service.notify_state_updated("auto_ping")


@contextmanager
def _worker_profile():
    # Gateway startup can register the worker before the first profile-bound turn.
    if not is_multiplex_active() or current_secret_scope() is not None:
        yield
        return
    home = get_hermes_home()
    binding = set_secret_scope(build_profile_secret_scope(home), profile_home=str(home))
    try:
        yield
    finally:
        reset_secret_scope(binding)


def tick(running=lambda: True):
    state = service.load_plugin_state()
    if state["pings_paused"]:
        return
    due = [(k, c.get("generation", c["revision"])) for k, c in state["auto_ping"].items()
           if c["mode"] != "off" and k not in state["parked_ids"] and c.get("next", 0) <= time.time()]
    if not due or not running():
        return
    with _worker_profile(), try_profile_lock("auto-ping.lock") as elected:
        if not elected or borrowed_pool_root(CODEX_PROVIDER_ID) is not None:
            return
        for key, revision in due:
            if not running():
                return
            claim = _check(key, revision, running)
            if claim:
                _dispatch(key, revision, *claim, running)


def gateway_process(*, startup=False):
    from gateway.status import get_running_pid, read_runtime_status

    status = read_runtime_status() or {}
    if status.get("pid") == os.getpid() and status.get("gateway_state") == "running":
        return get_running_pid(cleanup_stale=False) == os.getpid()
    return startup and (
        (status.get("pid") == os.getpid() and status.get("gateway_state") == "starting")
        or ("gateway" in sys.argv and "run" in sys.argv)
    )


def start_worker(ctx):
    if not hasattr(ctx, "on_unload") or not gateway_process(startup=True):
        return None
    home = get_hermes_home()
    if borrowed_pool_root(CODEX_PROVIDER_ID) is not None:
        return None
    workers = SHARED_RUNTIME.ping_workers
    stop = threading.Event()

    def running():
        return not stop.is_set() and get_hermes_home() == home and gateway_process()

    def run():
        while not stop.is_set():
            try:
                if running():
                    tick(running)
            except Exception as exc:
                logger.warning("Auto-ping check failed (%s)", type(exc).__name__)
            stop.wait(15)

    def unload():
        stop.set()
        with SHARED_RUNTIME.state_lock:
            if workers.get(home) is worker:
                workers.pop(home)

    with SHARED_RUNTIME.state_lock:
        if home in workers:
            return workers[home]
        worker = threading.Thread(target=copy_context().run, args=(run,), name="codex-auto-ping", daemon=True)
        ctx.on_unload(unload)
        worker.start()
        workers[home] = worker
        return worker
