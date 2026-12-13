"""Offline sandboxed acceptance tests for `codex-multi-account`."""

from __future__ import annotations

import base64
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import importlib
import json
import os
import shutil
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
_SANDBOX_ROOT = Path(tempfile.mkdtemp(prefix="codex-multi-acct-suite-"))
_ORIGINAL_ENV: dict[str, str | None] = {}

for _env_key, _sub in (
    ("HERMES_HOME", "hermes_home"),
    ("HOME", "user_home"),
    ("USERPROFILE", "user_home"),
    ("CODEX_HOME", "codex_home"),
    ("TMPDIR", "tmp"),
    ("TEMP", "tmp"),
    ("TMP", "tmp"),
):
    _ORIGINAL_ENV[_env_key] = os.environ.get(_env_key)
    _target = _SANDBOX_ROOT / _sub
    _target.mkdir(parents=True, exist_ok=True)
    os.environ[_env_key] = str(_target)

if str(REPO_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT.parent))

import importlib.util

_ROOT_SPEC = importlib.util.spec_from_file_location(
    "codex_multi_account_pkg",
    REPO_ROOT / "__init__.py",
    submodule_search_locations=[str(REPO_ROOT)],
)
assert _ROOT_SPEC is not None and _ROOT_SPEC.loader is not None
_ROOT_MOD = importlib.util.module_from_spec(_ROOT_SPEC)
sys.modules["codex_multi_account_pkg"] = _ROOT_MOD
_ROOT_SPEC.loader.exec_module(_ROOT_MOD)

commands = importlib.import_module("codex_multi_account_pkg.codex_pool.commands")
jwt_meta = importlib.import_module("codex_multi_account_pkg.codex_pool.jwt_meta")
oauth_flow = importlib.import_module("codex_multi_account_pkg.codex_pool.oauth_flow")
service = importlib.import_module("codex_multi_account_pkg.codex_pool.service")
virtual_providers = importlib.import_module("codex_multi_account_pkg.codex_pool.virtual_providers")

from agent.account_usage import AccountUsageSnapshot, AccountUsageWindow, CodexResetRedeemResult
from agent.credential_pool import AUTH_TYPE_API_KEY, AUTH_TYPE_OAUTH, STATUS_OK, PooledCredential, load_pool, persist_pool_entries
from providers import get_provider_profile


def _make_fake_jwt(
    *,
    email: str,
    account_id: str,
    sub: str,
    user_id: str = "",
    plan: str = "plus",
    exp_offset_s: int = 3600,
) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"RS256","typ":"JWT"}').decode("ascii").rstrip("=")
    auth_dict = {
        "chatgpt_account_id": account_id,
        "chatgpt_plan_type": plan,
        "chatgpt_data_residency": "us",
    }
    if user_id:
        auth_dict["chatgpt_user_id"] = user_id
    payload_dict = {
        "sub": sub,
        "exp": int(time.time()) + exp_offset_s,
        "https://api.openai.com/profile": {"email": email},
        "https://api.openai.com/auth": auth_dict,
    }
    payload_bytes = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
    payload = base64.urlsafe_b64encode(payload_bytes).decode("ascii").rstrip("=")
    return f"{header}.{payload}.sig"


def tearDownModule() -> None:
    try:
        virtual_providers.deactivate_virtual_providers_in_memory()
        oauth_flow.OAUTH_MANAGER.cancel_all()
    finally:
        for k, v in _ORIGINAL_ENV.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(_SANDBOX_ROOT, ignore_errors=True)


class CodexMultiAccountSuite(unittest.TestCase):
    def setUp(self) -> None:
        self.case_dir = Path(tempfile.mkdtemp(prefix="case-", dir=str(_SANDBOX_ROOT / "tmp")))
        self.hermes_home = self.case_dir / "hermes"
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        os.environ["HERMES_HOME"] = str(self.hermes_home)
        virtual_providers._CATALOG_CACHE.clear()

    def tearDown(self) -> None:
        virtual_providers.deactivate_virtual_providers_in_memory()
        oauth_flow.OAUTH_MANAGER.cancel_all()
        shutil.rmtree(self.case_dir, ignore_errors=True)

    def _seed_primary_and_secondary(self) -> tuple[str, str]:
        tok1 = _make_fake_jwt(email="alice@example.com", account_id="aaaa1111-1111", sub="user-1", plan="plus")
        tok2 = _make_fake_jwt(email="bob@example.com", account_id="bbbb2222-2222", sub="user-2", plan="plus")
        pool = load_pool("openai-codex")
        e1 = pool.add_entry(
            PooledCredential(
                provider="openai-codex",
                id="aaaa1111",
                label="device_code",
                auth_type=AUTH_TYPE_OAUTH,
                priority=0,
                source="device_code",
                access_token=tok1,
                refresh_token="rt-1",
                last_status=STATUS_OK,
            )
        )
        res2 = oauth_flow.commit_oauth_tokens(
            access_token=tok2,
            refresh_token="rt-2",
            source_flow="device_code",
        )
        self.assertTrue(res2["ok"])
        return e1.id, res2["data"]["id"]

    def test_humanizes_generic_device_code_label_and_keeps_existing_provider_id(self) -> None:
        id1, id2 = self._seed_primary_and_secondary()
        service.save_plugin_state({
            "parked_ids": [],
            "label_overrides": {},
            "seat_slugs": {id1: "codex-device-code"},
            "registered_seat_ids": ["codex-device-code"],
            "quota_cache": {},
        })
        overview = service.get_pool_overview(refresh_quota=False)
        acc1 = next(a for a in overview["accounts"] if a["id"] == id1)
        acc2 = next(a for a in overview["accounts"] if a["id"] == id2)
        self.assertEqual(acc1["label"], "alice")
        self.assertEqual(acc1["virtual_provider_id"], "codex-device-code")
        self.assertEqual(acc2["label"], "bob")
        self.assertEqual(acc2["virtual_provider_id"], "codex-bob")

        rename_res = service.rename_account(id1, "Nguyễn Công Việc")
        self.assertTrue(rename_res["ok"])
        after_rename = service.get_pool_overview(refresh_quota=False)
        renamed = next(a for a in after_rename["accounts"] if a["id"] == id1)
        self.assertEqual(renamed["label"], "Nguyễn Công Việc")
        self.assertEqual(renamed["virtual_provider_id"], "codex-device-code")

    def test_profile_scoped_sign_in_and_cancellation_during_exchange(self) -> None:
        from types import SimpleNamespace
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override

        manager = oauth_flow.OAUTH_MANAGER
        other = self.case_dir / "secondary"
        other.mkdir()
        entered = threading.Event()
        resume = threading.Event()
        issued = {"ok": True, "data": {"user_code": "demo", "device_auth_id": "sandbox", "interval": 2}}
        response = SimpleNamespace(status_code=200, content=True, json=lambda: {"authorization_code": "demo", "code_verifier": "demo"})
        account = _make_fake_jwt(email="member@example.com", account_id="sandbox", sub="member")

        def exchange(*args, **kwargs):
            entered.set()
            if not resume.wait(10):
                raise TimeoutError
            return {"ok": True, "data": {"access_token": account, "refresh_token": "dummy"}}

        with (
            patch.object(oauth_flow, "_request_device_code", return_value=issued),
            patch.object(oauth_flow.httpx.Client, "post", return_value=response),
            patch.object(oauth_flow, "_exchange_code_for_tokens", side_effect=exchange),
        ):
            scope = set_hermes_home_override(other)
            try:
                first = manager.start_session()["data"]["session_id"]
            finally:
                reset_hermes_home_override(scope)
            try:
                self.assertTrue(entered.wait(8))
                self.assertEqual(manager.active_sessions(), [])
                self.assertIsNone(manager.get_session(first))
                self.assertFalse(manager.cancel_session(first))
                second = manager.start_session()["data"]["session_id"]
                self.assertEqual([s["session_id"] for s in manager.active_sessions()], [second])
                self.assertTrue(manager.cancel_session(second))
            finally:
                resume.set()
            scope = set_hermes_home_override(other)
            try:
                self.assertEqual(manager.wait_for_session(first, 8)["status"], "approved")
                self.assertFalse(manager.cancel_session(first))
                self.assertEqual(len(load_pool("openai-codex").entries()), 1)
            finally:
                reset_hermes_home_override(scope)
            self.assertEqual(load_pool("openai-codex").entries(), [])
            entered.clear()
            resume.clear()
            pending = manager.start_session()["data"]["session_id"]
            try:
                self.assertTrue(entered.wait(8))
                worker = next(t for t in threading.enumerate() if t.name == "codex-pool-device-" + pending)
                self.assertTrue(manager.cancel_session(pending))
            finally:
                resume.set()
            worker.join(8)
            self.assertFalse(worker.is_alive())
            self.assertEqual(manager.get_session(pending)["status"], "cancelled")
            self.assertEqual(load_pool("openai-codex").entries(), [])

    def test_rename_collision_and_reimport_never_reassign_pinned_seat(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self.assertTrue(service.activate_chat_model(provider="codex-bob", model="gpt-6-sol")["ok"])
        self.assertTrue(service.rename_account(first, "bob")["ok"])
        self.assertEqual(get_provider_profile("codex-bob").entry_id, second)
        self.assertFalse(service.park_account("bob")["ok"])
        self.assertTrue(service.rename_account(second, "New label")["ok"])
        self.assertTrue(service.promote_account(second)["ok"])
        self.assertEqual(service.get_pool_overview()["chat_model"]["pinned_account_label"], "New label")
        self.assertEqual(get_provider_profile("codex-bob").entry_id, second)
        self.assertTrue(service.remove_account(second)["ok"])
        self.assertTrue(service.rename_account(first, "alice")["ok"])
        token = _make_fake_jwt(email="bob@example.com", account_id="bbbb2222-2222", sub="user-2")
        result = oauth_flow.commit_oauth_tokens(access_token=token, refresh_token="new", source_flow="device_code")
        self.assertTrue(result["ok"])
        service.get_pool_overview()
        virtual_providers.sync_virtual_providers()
        self.assertFalse(get_provider_profile("codex-bob").listed())
        self.assertTrue(service.get_pool_overview()["chat_model"]["seat_paused"])
        self.assertNotIn("codex-bob", [a["assigned_seat_id"] for a in service.get_pool_overview()["accounts"]])

    def test_quota_commit_preserves_external_move_and_removal(self) -> None:
        first, second = self._seed_primary_and_secondary()
        from codex_multi_account_pkg.codex_pool import availability

        def concurrent_move(*args, **kwargs):
            self.assertEqual(load_pool("openai-codex").move_entry(second, 0).id, second)
            return persist_pool_entries(*args, **kwargs)

        def concurrent_remove(*args, **kwargs):
            self.assertEqual(load_pool("openai-codex").remove_index(1).id, second)
            return persist_pool_entries(*args, **kwargs)

        with patch.object(availability, "persist_pool_entries", side_effect=concurrent_move):
            self._refresh(first, self._usage(100))
        self.assertEqual([e.id for e in load_pool("openai-codex").entries()], [second, first])
        with patch.object(availability, "persist_pool_entries", side_effect=concurrent_remove):
            self._refresh(first, self._usage(10))
        remaining = load_pool("openai-codex").entries()
        self.assertEqual([e.id for e in remaining], [first])
        self.assertNotEqual(remaining[0].last_status, "exhausted")

    def test_native_removal_during_park_retires_the_missing_account(self) -> None:
        from codex_multi_account_pkg.codex_pool import availability

        first, second = self._seed_primary_and_secondary()
        self._refresh(second, self._usage(35))
        self.assertTrue(service.rename_account(second, "work")["ok"])
        seat = service.get_pool_overview()["accounts"][1]["assigned_seat_id"]

        def remove_target(*args, **kwargs):
            self.assertEqual(load_pool("openai-codex").remove_index(2).id, second)
            return persist_pool_entries(*args, **kwargs)

        with patch.object(availability, "persist_pool_entries", side_effect=remove_target):
            result = service.park_account(second)
        self.assertFalse(result["ok"])
        self.assertIn("removed", result["error"])
        self.assertEqual([e.id for e in load_pool("openai-codex").entries()], [first])
        state = service.load_plugin_state()
        for key in ("parked_ids", "runtime_until", "quota_cache", "label_overrides", "seat_slugs"):
            self.assertNotIn(second, state[key])
        self.assertIn(seat, state["retired_seat_ids"])
        self.assertFalse(get_provider_profile(seat).listed())

    def test_weekly_exhaustion_preserves_priority_and_pauses_seat(self) -> None:
        id1, id2 = self._seed_primary_and_secondary()
        now_dt = datetime.now(UTC)

        def _fake_usage(provider: str, *, base_url=None, api_key=None, read_only=False, identity_id=None):
            self.assertTrue(read_only)
            self.assertTrue(str(identity_id or "").startswith("codex:"))
            ident = jwt_meta.extract_account_identity(api_key)
            if "alice" in ident.email:
                return AccountUsageSnapshot(
                    provider=provider,
                    source="usage_api",
                    fetched_at=now_dt,
                    plan="Plus",
                    windows=(
                        AccountUsageWindow(label="Weekly", used_percent=100.0, reset_at=now_dt + timedelta(hours=3)),
                    ),
                    details=("You have 3 resets banked - use /usage reset to activate",),
                    raw={"rate_limit_reset_credits": {"available_count": 3}},
                )
            return AccountUsageSnapshot(
                provider=provider,
                source="usage_api",
                fetched_at=now_dt,
                plan="Plus",
                windows=(
                    AccountUsageWindow(label="Session", used_percent=0.0, reset_at=now_dt + timedelta(hours=5)),
                    AccountUsageWindow(label="Weekly", used_percent=92.0, reset_at=now_dt + timedelta(days=4)),
                ),
                details=("You have 2 resets banked - use /usage reset to activate", "Credits balance: $12.50"),
                raw={"rate_limit_reset_credits": {"available_count": 2}},
            )

        with patch.object(service, "fetch_account_usage", side_effect=_fake_usage):
            ref_res = service.refresh_quotas(force=True)
        self.assertTrue(ref_res["ok"])
        self.assertFalse(ref_res["data"]["leader_rotated"])

        overview = service.get_pool_overview(refresh_quota=False)
        self.assertEqual(overview["summary"]["healthy"], 1)
        self.assertEqual(overview["summary"]["quota_exhausted"], 1)
        self.assertEqual(overview["summary"]["next_slot"], 2)
        self.assertEqual(overview["accounts"][1]["id"], id2)
        self.assertEqual(overview["accounts"][1]["status"], "ok")
        self.assertEqual(overview["accounts"][1]["quota"]["banked_resets"], 2)
        self.assertEqual(overview["accounts"][1]["quota"]["details"], ["Credits balance: $12.50"])

        exhausted_acc = overview["accounts"][0]
        self.assertEqual(exhausted_acc["id"], id1)
        self.assertEqual(exhausted_acc["status"], "quota_exhausted")
        self.assertEqual(exhausted_acc["status_detail"], "7d")
        self.assertEqual(exhausted_acc["quota"]["banked_resets"], 3)
        self.assertIsNone(exhausted_acc["virtual_provider_id"])

        active_seats = virtual_providers.sync_virtual_providers()
        self.assertEqual(active_seats, ["codex-bob"])
        exhausted_profile = get_provider_profile("codex-alice")
        if exhausted_profile is not None:
            self.assertFalse(exhausted_profile.listed())

        for strat in ("least_used", "round_robin", "random"):
            self.assertTrue(service.set_pool_strategy(strat)["ok"])
            live_pool = load_pool("openai-codex")
            with patch("hermes_cli.auth._probe_codex_quota_restored", return_value=False):
                picked = live_pool.select()
            self.assertIsNotNone(picked)
            self.assertEqual(picked.id, id2, f"Strategy {strat} must skip 100%-exhausted account {id1}")

        self.assertTrue(service.set_pool_strategy("round_robin")["ok"])
        before_id2 = next(e for e in load_pool("openai-codex").entries() if e.id == id2)
        park_exhausted = service.park_account(id1)
        self.assertTrue(park_exhausted["ok"])
        unpark_exhausted = service.unpark_account(id1)
        self.assertTrue(unpark_exhausted["ok"])
        self.assertEqual(unpark_exhausted["data"]["status"], "quota_exhausted")
        after_entries = load_pool("openai-codex").entries()
        rearmed_entry = next(e for e in after_entries if e.id == id1)
        after_id2 = next(e for e in after_entries if e.id == id2)
        self.assertEqual(rearmed_entry.last_status, "exhausted")
        self.assertEqual(rearmed_entry.last_error_reason, "proactive_window_pause")
        self.assertEqual(after_id2.request_count, before_id2.request_count)
        self.assertEqual(after_id2.priority, before_id2.priority)

    def _usage(self, used, seconds=600, weekly=None, week_seconds=3600, banked=0):
        now = datetime.now(UTC)
        windows = []
        if used is not None:
            reset = now + timedelta(seconds=seconds) if seconds is not None else None
            windows.append(AccountUsageWindow(label="Session", used_percent=used, reset_at=reset))
        if weekly is not None:
            windows.append(AccountUsageWindow(label="Weekly", used_percent=weekly, reset_at=now + timedelta(seconds=week_seconds)))
        return AccountUsageSnapshot(
            provider="openai-codex", source="usage_api", fetched_at=now, windows=tuple(windows),
            raw={"rate_limit_reset_credits": {"available_count": banked}},
        )

    def _refresh(self, account, usage):
        with patch.object(service, "fetch_account_usage", return_value=usage):
            return service.refresh_quotas(entry_id=account, force=True)["data"]

    def test_fill_first_reclaims_in_priority_order_without_reordering(self) -> None:
        ids = list(self._seed_primary_and_secondary())
        for number, plan in enumerate(("team", "free", "free", "free"), start=3):
            token = _make_fake_jwt(email=f"seat{number}@example.com", account_id=f"work-{number}", sub=str(number), plan=plan)
            added = oauth_flow.commit_oauth_tokens(access_token=token, refresh_token=f"rt-{number}", source_flow="device_code")
            ids.append(added["data"]["id"])
        self.assertTrue(service.set_pool_strategy("fill_first")["ok"])
        self.assertTrue(service.update_plugin_settings({"auto_promote_least_used": True})["ok"])

        def assert_next(slot):
            pool = load_pool("openai-codex")
            self.assertEqual([e.id for e in pool.entries()], ids)
            self.assertEqual(pool.select(model="gpt-6-sol").id, ids[slot - 1])
            self.assertEqual(service.get_pool_overview()["summary"]["next_slot"], slot)

        with patch("hermes_cli.auth._probe_codex_quota_restored", return_value=False):
            assert_next(1)
            self._refresh(ids[0], self._usage(100, 360))
            assert_next(2)
            self._refresh(ids[1], self._usage(100, 120))
            assert_next(3)
            moment = time.time()
            with patch("time.time", return_value=moment + 130):
                assert_next(2)
            with patch("time.time", return_value=moment + 370):
                assert_next(1)
                history = service.get_pool_overview()["history"]
        self.assertEqual([item["slot"] for item in reversed(history) if item["kind"] == "preferred"], [1, 2, 3, 2, 1])
        self.assertNotIn("@", json.dumps(history))

    def test_unknown_windows_keep_last_valid_exhaustion_and_missing_deadline_has_bounded_pause(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(99.96))
        self.assertEqual(service.get_pool_overview()["accounts"][0]["quota"]["session_used_pct"], 99.96)
        self._refresh(first, self._usage(100, None))
        with patch("hermes_cli.auth._probe_codex_quota_restored", return_value=False):
            self.assertEqual(load_pool("openai-codex").select().id, second)
        for failure in (None, self._usage(None), self._usage(None, weekly=30)):
            with patch("agent.credential_pool.CredentialPool.try_refresh_matching") as rotate:
                self.assertIn(first, self._refresh(first, failure)["errors"])
                rotate.assert_not_called()
            row = service.get_pool_overview()["accounts"][0]
            self.assertEqual(row["status"], "quota_exhausted")
            self.assertTrue(row["quota"]["uncertain"])
            self.assertIsNone(row["cooldown_remaining_seconds"])
        with patch("time.time", return_value=time.time() + 3610):
            self.assertTrue(service.get_pool_overview()["quota_stale"])
            self.assertEqual(service.get_pool_overview()["summary"]["next_slot"], 1)

    def test_longer_window_and_native_cooldown_win(self) -> None:
        first, _ = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(100, 300, 100, 60))
        view = service.get_pool_overview()["accounts"][0]
        self.assertEqual(view["status_detail"], "5h")
        with patch("time.time", return_value=time.time() + 65):
            self.assertEqual(service.get_pool_overview()["summary"]["next_slot"], 2)
        self.assertEqual(self._refresh(first, self._usage(0, weekly=0))["updated"], 1)
        deadline = time.time() + 1800
        pool = load_pool("openai-codex")
        pool.mark_exhausted_and_rotate(
            status_code=429, credential_id=first, failure_reason="rate_limit",
            error_context={"message": "rate limit", "reset_at": deadline},
        )
        self._refresh(first, self._usage(100, 120))
        self.assertAlmostEqual(load_pool("openai-codex").entries()[0].last_error_reset_at, deadline, delta=1)
        self._refresh(first, self._usage(100, 3000))
        self.assertGreater(load_pool("openai-codex").entries()[0].last_error_reset_at, deadline)
        self._refresh(first, self._usage(0))
        self.assertAlmostEqual(load_pool("openai-codex").entries()[0].last_error_reset_at, deadline, delta=1)
        service.park_account(first)
        service.unpark_account(first)
        with patch("time.time", return_value=time.time() + 130):
            self.assertEqual(service.get_pool_overview()["accounts"][0]["status"], "exhausted")

    def test_model_limits_survive_quota_recovery_and_park(self) -> None:
        first, second = self._seed_primary_and_secondary()
        model = "gpt-6-sol"
        other = "gpt-6-luna"
        service.activate_chat_model(model=model)
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0]["model_cooldowns"] = {model: time.time() + 7200, other: time.time() + 5400}
        rows[0]["model_cooldown_kinds"] = {model: "entitlement", other: "window"}
        persist_pool_entries("openai-codex", rows)
        self._refresh(first, self._usage(100))
        self._refresh(first, self._usage(10))
        service.park_account(first)
        service.unpark_account(first)
        view = service.get_pool_overview()
        self.assertEqual(view["summary"]["next_slot"], 2)
        self.assertIsNone(view["summary"]["active_account_label"])
        self.assertEqual(load_pool("openai-codex").select(model=model).id, second)
        self.assertEqual(load_pool("openai-codex").select(model="another").id, first)
        self.assertTrue(service.reset_account_cooldown(first, model=model)["ok"])
        self.assertEqual(load_pool("openai-codex").select(model=other).id, second)
        self.assertEqual(load_pool("openai-codex").select(model=model).id, first)

    def test_overlapping_refreshes_merge_only_their_own_accounts(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self._refresh(second, self._usage(15))
        started, resume = threading.Event(), threading.Event()
        first_token = load_pool("openai-codex").entries()[0].access_token

        def usage(provider, *, api_key, **kwargs):
            if api_key == first_token:
                started.set()
                if not resume.wait(10):
                    raise TimeoutError
                return self._usage(20)
            return self._usage(100)

        with patch.object(service, "fetch_account_usage", side_effect=usage) as fetch, ThreadPoolExecutor(1) as workers:
            future = workers.submit(service.refresh_quotas, entry_id=first, force=True)
            try:
                self.assertTrue(started.wait(10))
                service.refresh_quotas(entry_id=second, force=True)
                service.refresh_quotas(entry_id=first, force=True)
            finally:
                resume.set()
            self.assertEqual(future.result(10)["data"]["updated"], 1)
            self.assertEqual(fetch.call_count, 2)
        view = service.get_pool_overview()
        self.assertEqual([a["quota"]["session_used_pct"] for a in view["accounts"]], [20, 100])

    def test_targeted_reauthentication_rejects_account_switch(self) -> None:
        _, second = self._seed_primary_and_secondary()
        previous = load_pool("openai-codex").entries()[1]
        wrong = _make_fake_jwt(email="bob@example.com", account_id="different", sub="user-2")
        with patch.object(service, "fetch_account_usage") as refresh:
            result = service.import_accounts_from_json(
                {"tokens": {"access_token": wrong, "refresh_token": "dummy"}}, target_entry_id=second,
            )
            self.assertFalse(result["ok"])
            refresh.assert_not_called()
        self.assertEqual(load_pool("openai-codex").entries()[1], previous)

    def test_confirmed_reset_survives_failed_followup_and_blocks_duplicate(self) -> None:
        first, _ = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(100, banked=2))
        receipt = CodexResetRedeemResult(status="reset", message="Done", available_count=1, windows_reset=2)
        with patch.object(service, "redeem_codex_reset_credit", return_value=receipt) as redeem, patch.object(service, "fetch_account_usage", return_value=None):
            self.assertTrue(service.redeem_account_reset(first)["ok"])
            self.assertFalse(service.redeem_account_reset(first)["ok"])
            redeem.assert_called_once()
        view = service.get_pool_overview()
        self.assertEqual(view["summary"]["next_slot"], 1)
        self.assertTrue(view["accounts"][0]["quota"]["uncertain"])
        self.assertIsNone(view["accounts"][0]["quota"]["session_used_pct"])

    def test_auto_reset_only_runs_for_confirmed_shared_codex_demand(self) -> None:
        self._seed_primary_and_secondary()
        self.assertTrue(service.activate_chat_model(model="gpt-6-sol")["ok"])
        self.assertTrue(service.update_plugin_settings({"auto_redeem_reset": True})["ok"])
        hooks = {}
        ctx = unittest.mock.Mock(plugin_id="hermes_validate_probe_plugin")
        ctx.register_hook.side_effect = lambda name, callback: hooks.update({name: callback})
        _ROOT_MOD.register(ctx)

        def fire(name, **kwargs):
            hooks[name](**kwargs)
            for worker in threading.enumerate():
                if worker.name == "codex-quota-refresh":
                    worker.join(15)
                    self.assertFalse(worker.is_alive())

        request = {"model": "gpt-6-sol", "session_id": "session", "api_request_id": "request"}
        receipt = CodexResetRedeemResult(status="reset", message="Done", available_count=0)
        with (
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._usage(100, banked=1)),
            patch.object(service, "redeem_codex_reset_credit", return_value=receipt) as spend,
        ):
            fire("on_session_open", reason="resume", session_id="session")
            fire("post_llm_call", **request)
            spend.assert_not_called()
            fire("api_request_error", provider="other", status_code=429, **request)
            fire("api_request_error", provider="openai-codex", status_code=500, **request)
            fire("api_request_error", provider="openai-codex", model="gpt-6-sol", status_code=429)
            spend.assert_not_called()
            entered, release = threading.Event(), threading.Event()

            def refresh():
                entered.set()
                if not release.wait(10):
                    raise TimeoutError

            with patch.object(_ROOT_MOD, "refresh_quotas", side_effect=refresh):
                hooks["on_session_open"]()
                try:
                    self.assertTrue(entered.wait(8))
                    hooks["api_request_error"](provider="openai-codex", status_code=429, **request)
                finally:
                    release.set()
                for worker in threading.enumerate():
                    if worker.name == "codex-quota-refresh":
                        worker.join(15)
                        self.assertFalse(worker.is_alive())
            spend.assert_called_once()
            fire("api_request_error", provider="openai-codex", status_code=429, **request)
            spend.assert_called_once()

    def test_reset_rejects_old_observations_past_retry_interval(self) -> None:
        first, _ = self._seed_primary_and_secondary()
        old = self._usage(100, 5400, banked=2)
        self._refresh(first, old)
        receipt = CodexResetRedeemResult(status="reset", message="Done", available_count=1)
        with patch.object(service, "redeem_codex_reset_credit", return_value=receipt), patch.object(service, "fetch_account_usage", return_value=None):
            self.assertTrue(service.redeem_account_reset(first)["ok"])
        with patch("time.time", return_value=time.time() + 65):
            self.assertEqual(self._refresh(first, old)["updated"], 0)
            repeated = self._usage(100, banked=1)
            repeated = replace(repeated, windows=old.windows)
            self.assertEqual(self._refresh(first, repeated)["updated"], 0)
            view = service.get_pool_overview()
            self.assertEqual(view["summary"]["next_slot"], 1)
            self.assertEqual(view["accounts"][0]["quota"]["banked_resets"], 1)
            self.assertEqual(self._refresh(first, self._usage(5, 18000, banked=1))["updated"], 1)
            self.assertEqual(service.get_pool_overview()["accounts"][0]["quota"]["session_used_pct"], 5)
            replay = replace(self._usage(100, banked=2), windows=old.windows)
            self.assertEqual(self._refresh(first, replay)["updated"], 0)
            account = service.get_pool_overview()["accounts"][0]
            self.assertEqual(account["status"], "ok")
            self.assertEqual(account["quota"]["banked_resets"], 1)
            self.assertEqual(self._refresh(first, self._usage(100, 18000, banked=1))["updated"], 1)
            self.assertEqual(service.get_pool_overview()["summary"]["next_slot"], 2)

    def test_unverified_quota_cannot_win_balance_or_break_overview(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(80, weekly=80))
        self._refresh(second, None)
        result = service.balance_least_used()
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["id"], first)
        state = service.load_plugin_state()
        state["quota_cache"][second] = {"banked_resets": "bad", "session_used_pct": 100, "fetched_at": time.time()}
        service.save_plugin_state(state)
        data = service.get_pool_overview()["accounts"]
        self.assertEqual(data[0]["quota"]["session_used_pct"], 80)
        self.assertTrue(data[1]["quota"]["uncertain"])
        self.assertEqual(data[1]["quota"]["banked_resets"], 0)
        self._refresh(first, None)
        self.assertFalse(service.balance_least_used()["ok"])
        self.assertEqual([r.id for r in load_pool("openai-codex").entries()], [first, second])

    def test_corrupt_quota_fields_stay_isolated_and_can_be_refreshed(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(12))
        state = service.load_plugin_state()
        for bad in ({"fetched_at": 10**370}, {"last_attempt_at": 10**25}, {"extra_windows": [float("inf")]}, {"reset_windows": "broken"}):
            with self.subTest(field=next(iter(bad))):
                state["quota_cache"][second] = {"fetched_at": time.time(), "session_used_pct": 42, **bad}
                service.save_plugin_state(state)
                view = service.get_pool_overview()
                json.dumps(view, allow_nan=False)
                self.assertEqual(view["accounts"][0]["quota"]["session_used_pct"], 12)
                self.assertTrue(view["accounts"][1]["quota"]["uncertain"])
                self.assertEqual(self._refresh(second, self._usage(40))["updated"], 1)
                self.assertFalse(service.get_pool_overview()["accounts"][1]["quota"]["uncertain"])

    def test_batch_import_refuses_non_string_credentials(self) -> None:
        with patch.object(service, "fetch_account_usage", return_value=None) as fetch:
            for value in (123, ["wrong"], {"wrong": True}, True):
                for key in ("access_token", "refresh_token"):
                    record = {"access_token": "dummy", "refresh_token": "dummy", key: value}
                    self.assertFalse(service.import_accounts_from_json(record)["ok"])
            fetch.assert_not_called()
        self.assertEqual(load_pool("openai-codex").entries(), [])

    def test_auto_reset_requires_opt_in_and_fresh_exhaustion_on_every_account(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self.assertTrue(service.activate_chat_model(model="gpt-6-sol")["ok"])
        self._refresh(first, self._usage(100, banked=2))
        self._refresh(second, self._usage(100))
        with patch.object(service, "redeem_codex_reset_credit", side_effect=TimeoutError) as redeem:
            service.maybe_redeem_reset("gpt-6-sol")
            redeem.assert_not_called()
            service.update_plugin_settings({"auto_redeem_reset": True})
            with patch.object(service, "fetch_account_usage", side_effect=[self._usage(100, banked=1), self._usage(40)]):
                service.maybe_redeem_reset("gpt-6-sol")
            redeem.assert_not_called()
            self._refresh(second, self._usage(100))
            with patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._usage(100, banked=2)):
                service.maybe_redeem_reset("gpt-6-sol")
                service.maybe_redeem_reset("gpt-6-sol")
            redeem.assert_called_once()
            self.assertFalse(redeem.call_args.kwargs["force"])
            self.assertTrue(service.get_pool_overview()["reset_pending"])

    def test_background_hooks_share_one_refresh_and_keep_fill_first_order(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self.assertTrue(service.update_plugin_settings({"auto_promote_least_used": True})["ok"])
        self.assertTrue(service.set_pool_strategy("fill_first")["ok"])
        started, release = threading.Event(), threading.Event()
        hooks = {}
        ctx = unittest.mock.Mock(plugin_id="hermes_validate_probe_plugin")
        ctx.register_hook.side_effect = lambda name, callback: hooks.update({name: callback})
        _ROOT_MOD.register(ctx)
        workers = []
        first_token = load_pool("openai-codex").entries()[0].access_token

        def usage(provider, *, api_key, **kwargs):
            workers.append(threading.current_thread())
            started.set()
            if not release.wait(8):
                raise TimeoutError
            return self._usage(100 if api_key == first_token else 10)

        with patch.object(service, "fetch_account_usage", side_effect=usage):
            hooks["on_session_open"]()
            try:
                self.assertTrue(started.wait(8))
                hooks["post_llm_call"](model="gpt-6-sol")
            finally:
                release.set()
                for worker in set(workers):
                    worker.join(12)
        self.assertEqual(len(workers), 2)
        self.assertIs(workers[0], workers[1])
        self.assertFalse(workers[0].is_alive())
        self.assertEqual([e.id for e in load_pool("openai-codex").entries()], [first, second])
        self.assertEqual(service.get_pool_overview()["summary"]["next_slot"], 2)

    def test_auto_reset_serializes_a_manual_attempt_against_another_account(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self.assertTrue(service.activate_chat_model(model="gpt-6-sol")["ok"])
        self.assertTrue(service.update_plugin_settings({"auto_redeem_reset": True})["ok"])
        for account in (first, second):
            self._refresh(account, self._usage(100, banked=1))
        started, release = threading.Event(), threading.Event()

        def redeem(**kwargs):
            started.set()
            if not release.wait(10):
                raise TimeoutError
            return CodexResetRedeemResult(status="reset", message="Redeemed", available_count=0, windows_reset=1)

        def usage(*args, **kwargs):
            return self._usage(0 if started.is_set() else 100, banked=1)

        with (
            patch.object(service, "fetch_account_usage", side_effect=usage),
            patch.object(service, "redeem_codex_reset_credit", side_effect=redeem) as spend,
            ThreadPoolExecutor(1) as workers,
        ):
            future = workers.submit(service.maybe_redeem_reset, "gpt-6-sol")
            try:
                self.assertTrue(started.wait(10))
                self.assertFalse(service.redeem_account_reset(second)["ok"])
            finally:
                release.set()
            self.assertTrue(future.result(10)["ok"])
            spend.assert_called_once()
        self.assertEqual(service.get_pool_overview()["summary"]["next_slot"], 1)

    def test_expired_quota_reset_window_clears_exhausted_state_automatically(self) -> None:
        id1, _id2 = self._seed_primary_and_secondary()
        self._refresh(id1, self._usage(100))
        past_iso = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
        service.save_plugin_state({
            "parked_ids": [],
            "label_overrides": {},
            "seat_slugs": {},
            "registered_seat_ids": [],
            "quota_cache": {
                id1: {
                    "fetched_at": time.time() - 60,
                    "weekly_used_pct": 100.0,
                    "weekly_reset_at": past_iso,
                    "banked_resets": 1,
                }
            },
        })
        overview = service.get_pool_overview(refresh_quota=False)
        acc1 = next(a for a in overview["accounts"] if a["id"] == id1)
        self.assertEqual(acc1["status"], "ok")
        self.assertIsNone(acc1["quota"]["weekly_used_pct"])
        self.assertTrue(overview["quota_stale"])
        reloaded_entry = next(e for e in load_pool("openai-codex").entries() if e.id == id1)
        self.assertNotEqual(reloaded_entry.last_status, "exhausted")

    def test_redeem_banked_reset_restores_quota_and_clears_exhaustion(self) -> None:
        id1, _id2 = self._seed_primary_and_secondary()
        now_dt = datetime.now(UTC)
        service.save_plugin_state({
            "parked_ids": [],
            "label_overrides": {},
            "seat_slugs": {},
            "registered_seat_ids": [],
            "quota_cache": {
                id1: {
                    "fetched_at": time.time(),
                    "weekly_used_pct": 100.0,
                    "weekly_reset_at": (now_dt + timedelta(hours=2)).isoformat(),
                    "banked_resets": 3,
                }
            },
        })

        def _post_redeem_usage(provider: str, *, base_url=None, api_key=None, read_only=False, identity_id=None):
            return AccountUsageSnapshot(
                provider=provider,
                source="usage_api",
                fetched_at=datetime.now(UTC),
                plan="Plus",
                windows=(
                    AccountUsageWindow(label="Session", used_percent=0.0, reset_at=now_dt + timedelta(hours=5)),
                    AccountUsageWindow(label="Weekly", used_percent=0.0, reset_at=now_dt + timedelta(days=7)),
                ),
                raw={"rate_limit_reset_credits": {"available_count": 2}},
            )

        with patch.object(
            service,
            "redeem_codex_reset_credit",
            return_value=CodexResetRedeemResult(
                status="reset",
                message="Reset redeemed - limits restored.",
                available_count=2,
                windows_reset=2,
            ),
        ) as mock_redeem, patch.object(service, "fetch_account_usage", side_effect=_post_redeem_usage):
            cmd_out = commands.handle_slash_command(f"redeem-reset {id1}")

        self.assertIn("Reset redeemed", cmd_out)
        mock_redeem.assert_called_once()
        after = service.get_pool_overview(refresh_quota=False)
        acc1 = next(a for a in after["accounts"] if a["id"] == id1)
        self.assertEqual(acc1["status"], "ok")
        self.assertEqual(acc1["quota"]["weekly_used_pct"], 0.0)
        self.assertEqual(acc1["quota"]["banked_resets"], 2)

    def test_duplicate_principal_rejected_and_slash_login_starts_cleanly(self) -> None:
        _id1, _id2 = self._seed_primary_and_secondary()
        dup_tok = _make_fake_jwt(email="alice@example.com", account_id="aaaa1111-1111", sub="user-1", plan="plus")
        dup_res = oauth_flow.commit_oauth_tokens(
            access_token=dup_tok,
            refresh_token="rt-dup",
            source_flow="device_code",
        )
        self.assertTrue(dup_res["ok"])
        self.assertEqual(dup_res["data"]["outcome"], "already_exists")

        with patch.object(
            oauth_flow,
            "_request_device_code",
            return_value={
                "ok": True,
                "data": {"user_code": "ABCD-1234", "device_auth_id": "dev-1", "interval": 5},
            },
        ):
            out = commands.handle_slash_command("login --label team-seat")
        self.assertIn("ABCD-1234", out)
        self.assertEqual(len(oauth_flow.OAUTH_MANAGER.active_sessions()), 1)
        oauth_flow.OAUTH_MANAGER.cancel_all()
        self.assertEqual(len(oauth_flow.OAUTH_MANAGER.active_sessions()), 0)

        with patch.object(service, "_refresh_accounts", return_value={"ok": True, "data": {}}) as mock_ref:
            service.complete_oauth_login({"id": _id2, "outcome": "added"})
        mock_ref.assert_called_once_with({_id2}, force=True, reason="oauth_completed")

        idp_tok1 = _make_fake_jwt(email="idp-user@gmail.com", account_id="d1122334-4444", sub="google-oauth2|111", user_id="user-idp-same", plan="plus")
        added_res = oauth_flow.commit_oauth_tokens(access_token=idp_tok1, refresh_token="rt-idp-1", source_flow="device_code")
        self.assertTrue(added_res["ok"])
        self.assertEqual(added_res["data"]["outcome"], "added")
        id3 = added_res["data"]["id"]

        idp_tok2 = _make_fake_jwt(email="idp-user@gmail.com", account_id="d1122334-4444", sub="auth0|999", user_id="user-idp-same", plan="plus")
        cross_idp_dup = oauth_flow.commit_oauth_tokens(access_token=idp_tok2, refresh_token="rt-idp-2", source_flow="device_code")
        self.assertTrue(cross_idp_dup["ok"])
        self.assertEqual(cross_idp_dup["data"]["outcome"], "already_exists")

        entries = load_pool("openai-codex").entries()
        payloads = []
        for entry in entries:
            row = entry.to_dict()
            if entry.id == id3:
                row["model_cooldowns"] = {"gpt-6-sol": time.time() + 3600}
                row["model_cooldown_kinds"] = {"gpt-6-sol": "entitlement"}
            payloads.append(row)
        persist_pool_entries("openai-codex", payloads)

        reauth_res = oauth_flow.commit_oauth_tokens(access_token=idp_tok2, refresh_token="rt-idp-3", source_flow="device_code", target_entry_id=id3)
        self.assertTrue(reauth_res["ok"])
        self.assertEqual(reauth_res["data"]["outcome"], "reauthenticated")
        reauthed_entry = next(e for e in load_pool("openai-codex").entries() if e.id == id3)
        self.assertIsNone(reauthed_entry.model_cooldowns)
        self.assertIsNone(reauthed_entry.model_cooldown_kinds)

    def test_settings_update_and_park_unpark_preserve_virtual_provider_lifecycle(self) -> None:
        from hermes_cli.model_retirement import model_retirement
        from hermes_cli.runtime_provider import _is_other_provider_inference_host, resolve_runtime_provider

        id1, id2 = self._seed_primary_and_secondary()
        upd = service.update_plugin_settings({"quota_refresh_minutes": 15, "auto_promote_least_used": True})
        self.assertTrue(upd["ok"])
        self.assertEqual(upd["data"]["quota_refresh_minutes"], 15)
        self.assertTrue(upd["data"]["auto_promote_least_used"])

        park_res = service.park_account(id1)
        self.assertTrue(park_res["ok"])
        seats_parked = virtual_providers.sync_virtual_providers()
        self.assertEqual(seats_parked, ["codex-bob"])

        unpark_res = service.unpark_account(id1)
        self.assertTrue(unpark_res["ok"])

        load_pool("codex-alice").add_entry(
            PooledCredential(
                provider="codex-alice",
                id=f"ref-{id1[:8]}",
                label="alice",
                auth_type=AUTH_TYPE_API_KEY,
                priority=0,
                source=virtual_providers.POINTER_SOURCE,
                access_token=f"{virtual_providers.POINTER_PREFIX}{id1}",
                last_status=STATUS_OK,
            )
        )
        seats_unparked = virtual_providers.sync_virtual_providers()
        self.assertEqual(seats_unparked, ["codex-alice", "codex-bob"])
        self.assertIsNotNone(id2)
        self.assertFalse(any(e.source == virtual_providers.POINTER_SOURCE for e in load_pool("codex-alice").entries()))

        entry1 = next(e for e in load_pool("openai-codex").entries() if e.id == id1)
        rt = resolve_runtime_provider(requested="codex-alice", target_model="gpt-6-sol")
        self.assertEqual(rt["base_url"], "https://chatgpt.com/backend-api/codex")
        self.assertFalse(str(rt["api_key"]).startswith(virtual_providers.POINTER_PREFIX))
        self.assertEqual(rt["api_key"], entry1.access_token)
        self.assertFalse(_is_other_provider_inference_host("openai-codex", "https://chatgpt.com/backend-api/codex"))

        seat_prof = get_provider_profile("codex-alice")
        self.assertIsNotNone(seat_prof)
        self.assertEqual(seat_prof.get_model_context_length("gpt-6.1-sol"), 500_000)
        self.assertEqual(seat_prof.get_model_context_length("gpt-6.2-sol"), 500_000)
        self.assertEqual(seat_prof.get_model_context_length("gpt-6-sol"), 272_000)
        self.assertEqual(seat_prof.get_model_context_length("gpt-6.2-sol-900k"), 872_000)
        with patch("hermes_cli.version_info.hermes_user_agent", return_value="HermesAgent/1.0.2"):
            headers = seat_prof.client_headers(base_url="https://chatgpt.com/backend-api/codex") or {}
            self.assertEqual(headers.get("User-Agent"), "HermesAgent/1.0.2")
        with (
            patch("hermes_cli.version_info.hermes_user_agent", return_value="HermesAgent/unknown"),
            patch.object(jwt_meta, "pkg_version", side_effect=jwt_meta.PackageNotFoundError("hermes-agent")),
        ):
            fallback_headers = seat_prof.client_headers(base_url="https://chatgpt.com/backend-api/codex") or {}
            self.assertEqual(fallback_headers.get("User-Agent"), "HermesAgent/0.23.0")
            self.assertNotIn("0.21.4", str(fallback_headers.get("User-Agent") or ""))

        cache_path = Path(os.environ["CODEX_HOME"]) / "models_cache.json"
        live_cache_path = self.hermes_home / "provider_models_cache.json"
        try:
            cache_path.write_text(
                json.dumps({
                    "models": [
                        {"slug": "gpt-5.4", "priority": 1},
                        {"slug": "gpt-5.5", "priority": 2},
                        {"slug": "gpt-6.2-sol", "priority": 3},
                        {"slug": "gpt-6-sol", "priority": 4},
                    ]
                }),
                encoding="utf-8",
            )
            curated = virtual_providers._curated_codex_tuple()
            self.assertEqual([m for m in curated if model_retirement("openai-codex", m) is not None], [])
            self.assertNotIn("gpt-6.2-sol", curated)
            self.assertIn("gpt-6-sol", curated)

            live_models = [f"m-{i}-sol" for i in range(16)]
            live_models[:4] = ["gpt-6.3-astra", "gpt-6.3-astra-900k", "gpt-6.2-sol", "gpt-6-sol"]
            live_cache_path.write_text(
                json.dumps({"openai-codex": {"models": [*live_models, "gpt-5.4"]}}),
                encoding="utf-8",
            )
            overview_live = service.get_pool_overview(refresh_quota=False)
            avail = overview_live["chat_model"]["available_models"]
            self.assertGreater(len(avail), 12)
            self.assertIn("gpt-6.3-astra", avail)
            self.assertIn("gpt-6.2-sol", avail)
            self.assertNotIn("gpt-5.4", avail)
            self.assertEqual(overview_live["chat_model"]["recommended_model"], "gpt-6.3-astra")

            called_urls: list[str] = []

            class _FakeResp:
                def __init__(self, code: int, body: dict):
                    self.status_code = code
                    self._body = body
                    self.content = b"{}"

                def json(self):
                    return self._body

            def _fake_get(_self, url, headers=None):
                called_urls.append(url)
                if "client_version=99.0.0" in url:
                    return _FakeResp(200, {"models": []})
                return _FakeResp(200, {"models": [{"slug": "gpt-6.3-astra", "visibility": "list", "priority": 1}]})

            with patch("httpx.Client.get", _fake_get):
                fetched = virtual_providers._fetch_live_codex_models(entry1.access_token, "https://chatgpt.com/backend-api/codex")
            self.assertIsNotNone(fetched)
            self.assertIn("gpt-6.3-astra", fetched)
            self.assertEqual(len(called_urls), 2)
            self.assertIn("client_version=99.0.0", called_urls[0])
            self.assertIn("client_version=0.0.0", called_urls[1])
        finally:
            cache_path.unlink(missing_ok=True)
            live_cache_path.unlink(missing_ok=True)

        lang_ok = service.update_plugin_settings({"ui_language": "vi"})
        self.assertTrue(lang_ok["ok"])
        self.assertEqual(lang_ok["data"]["ui_language"], "vi")
        lang_bad = service.update_plugin_settings({"ui_language": "fr"})
        self.assertFalse(lang_bad["ok"])

    def test_chat_model_routing_switch_and_three_account_slot_reordering(self) -> None:
        from hermes_cli.config import load_config, save_config
        from hermes_cli.model_retirement import find_retired_primary_model

        id1, id2 = self._seed_primary_and_secondary()
        tok3 = _make_fake_jwt(email="seatthree@gmail.com", account_id="c9988776-3333", sub="user-3", plan="pro")
        res3 = oauth_flow.commit_oauth_tokens(access_token=tok3, refresh_token="rt-3", source_flow="device_code")
        self.assertTrue(res3["ok"])
        id3 = res3["data"]["id"]

        cfg = load_config()
        cfg["model"] = {"provider": "nous", "default": "upstage/solar-mini4:free"}
        save_config(cfg)

        before = service.get_pool_overview(refresh_quota=False)
        self.assertFalse(before["chat_model"]["using_any_codex"])
        self.assertEqual(before["chat_model"]["provider"], "nous")

        slash_default = commands.handle_slash_command("activate openai-codex")
        self.assertIn("gpt-6-sol", slash_default)
        self.assertEqual(load_config()["model"]["default"], "gpt-6-sol")
        self.assertIsNone(find_retired_primary_model(load_config()))

        slash_act = commands.handle_slash_command("activate openai-codex gpt-6-sol")
        self.assertIn("openai-codex", slash_act)
        after_pool = service.get_pool_overview(refresh_quota=False)
        self.assertTrue(after_pool["chat_model"]["using_codex_pool"])
        self.assertTrue(after_pool["chat_model"]["using_any_codex"])
        self.assertEqual(after_pool["chat_model"]["model"], "gpt-6-sol")

        seat_act = service.activate_chat_model(provider="codex-bob", model="gpt-6-luna")
        self.assertTrue(seat_act["ok"], f"Seat activation failed: {seat_act}")
        after_seat = service.get_pool_overview(refresh_quota=False)
        self.assertTrue(after_seat["chat_model"]["using_codex_seat"])
        self.assertEqual(after_seat["chat_model"]["pinned_account_label"], "bob")
        self.assertEqual(after_seat["chat_model"]["model"], "gpt-6-luna")

        move_out = commands.handle_slash_command(f"move {id3} 2")
        self.assertIn("slot #2", move_out)
        reordered = [a["id"] for a in service.get_pool_overview(refresh_quota=False)["accounts"]]
        self.assertEqual(reordered, [id1, id3, id2])

    def test_dashboard_manifest_and_fastapi_routes_mount_cleanly(self) -> None:
        from codex_multi_account_pkg.codex_pool import PLUGIN_VERSION

        dash_manifest = json.loads((REPO_ROOT / "dashboard" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(dash_manifest.get("name"), "codex-multi-account")
        self.assertEqual(dash_manifest.get("api"), "plugin_api.py")
        self.assertEqual(dash_manifest.get("version"), PLUGIN_VERSION)
        self.assertTrue((REPO_ROOT / "dashboard" / dash_manifest["api"]).is_file())

        api_spec = importlib.util.spec_from_file_location(
            "codex_multi_account_api_test",
            REPO_ROOT / "dashboard" / "plugin_api.py",
        )
        assert api_spec is not None and api_spec.loader is not None
        api_mod = importlib.util.module_from_spec(api_spec)
        api_spec.loader.exec_module(api_mod)
        route_paths = {getattr(r, "path", "") for r in api_mod.router.routes}
        self.assertIn("/state", route_paths)
        self.assertIn("/refresh-quota", route_paths)
        self.assertIn("/accounts/import-json", route_paths)
        self.assertIn("/accounts/{entry_id}/redeem-reset", route_paths)
        self.assertIn("/activate-model", route_paths)
        self.assertIn("/settings", route_paths)

    def test_json_import_supports_cli_bulk_9router_encrypted_error_and_api(self) -> None:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        tok_cli = _make_fake_jwt(email="cli-seat@gmail.com", account_id="a1010101-1111", sub="sub-cli", user_id="u-cli")
        tok_r1 = _make_fake_jwt(email="bulk1@outlook.com", account_id="b2020202-2222", sub="sub-r1", user_id="u-r1")
        tok_r2 = _make_fake_jwt(email="bulk2@outlook.com", account_id="c3030303-3333", sub="sub-r2", user_id="u-r2")
        tok_api = _make_fake_jwt(email="api-seat@gmail.com", account_id="d4040404-4444", sub="sub-api", user_id="u-api")
        tok_file = _make_fake_jwt(email="file-seat@gmail.com", account_id="e5050505-5555", sub="sub-file", user_id="u-file")

        with patch.object(service, "_refresh_accounts", return_value={"ok": True, "data": {}}) as mock_refresh:
            cli_res = service.import_accounts_from_json({
                "tokens": {"access_token": tok_cli, "refresh_token": "rt-secret-cli-1"},
            })
            self.assertTrue(cli_res["ok"])
            self.assertEqual(cli_res["data"]["added"], 1)
            self.assertNotIn("rt-secret-cli-1", json.dumps(cli_res))

            bulk_res = service.import_accounts_from_json({
                "providerConnections": [
                    {"provider": "anthropic", "accessToken": "ignored", "refreshToken": "ignored"},
                    {"provider": "codex", "name": "cli-seat@gmail.com", "email": "cli-seat@gmail.com", "accessToken": tok_cli, "refreshToken": "rt-secret-dup"},
                    {"provider": "codex", "name": "bulk1@outlook.com", "email": "bulk1@outlook.com", "accessToken": tok_r1, "refreshToken": "rt-secret-bulk-1"},
                    {"provider": "codex", "data": json.dumps({"accessToken": tok_r2, "refreshToken": "rt-secret-bulk-2"}), "email": "bulk2@outlook.com"},
                ]
            })
            self.assertTrue(bulk_res["ok"])
            self.assertEqual(bulk_res["data"]["added"], 2)
            self.assertEqual(bulk_res["data"]["already_exists"], 1)
            self.assertEqual(bulk_res["data"]["skipped"], 1)
            self.assertNotIn("rt-secret-bulk", json.dumps(bulk_res))

            enc_res = service.import_accounts_from_json({"version": 1, "kind": "codex", "ciphertext": "abc", "nonce": "xyz"})
            self.assertFalse(enc_res["ok"])
            self.assertIn("ciphertext", enc_res["error"].lower())

            api_mod_name = "codex_multi_account_api_import_test"
            api_spec = importlib.util.spec_from_file_location(api_mod_name, REPO_ROOT / "dashboard" / "plugin_api.py")
            assert api_spec is not None and api_spec.loader is not None
            api_mod = importlib.util.module_from_spec(api_spec)
            sys.modules[api_mod_name] = api_mod
            try:
                api_spec.loader.exec_module(api_mod)
                app = FastAPI()
                app.include_router(api_mod.router)
                client = TestClient(app)
                http_res = client.post(
                    "/accounts/import-json",
                    json={"payload": {"accounts": [{"access_token": tok_api, "refresh_token": "rt-secret-api-1"}]}, "label": "API Seat"},
                )
            finally:
                sys.modules.pop(api_mod_name, None)
            self.assertEqual(http_res.status_code, 200)
            body = http_res.json()
            self.assertEqual(body["import_result"]["added"], 1)
            self.assertEqual(len(body["accounts"]), 4)
            self.assertNotIn("rt-secret-api-1", json.dumps(body))

            import_file = self.case_dir / "bulk_test_accounts.json"
            try:
                import_file.write_text(json.dumps({"access_token": tok_file, "refresh_token": "rt-secret-file-1"}), encoding="utf-8")
                cmd_out = commands.handle_slash_command(f"import-json {import_file} --label FileSeat")
                self.assertIn("added 1", cmd_out)
                self.assertIn("FileSeat", cmd_out)
                self.assertNotIn("rt-secret-file-1", cmd_out)
            finally:
                import_file.unlink(missing_ok=True)

            self.assertEqual(mock_refresh.call_count, 4)
            self.assertEqual(len(mock_refresh.call_args_list[1].args[0]), 2)

        self.assertEqual(len(load_pool("openai-codex").entries()), 5)

    def test_cli_status_matches_model_eligibility_and_documents_targeted_reset(self) -> None:
        self._seed_primary_and_secondary()
        self.assertTrue(service.activate_chat_model(model="gpt-6-sol")["ok"])
        rows = [entry.to_dict() for entry in load_pool("openai-codex").entries()]
        rows[0]["model_cooldowns"] = {"gpt-6-sol": time.time() + 60}
        persist_pool_entries("openai-codex", rows)
        self.assertEqual(service.get_pool_overview()["summary"]["eligible"], 1)
        self.assertIn("1/2 ready", commands.handle_slash_command("status"))
        self.assertIn("reset [id|label|#] [model]", commands.handle_slash_command("help"))

    def test_import_coalesces_updates_and_rename_keeps_registry_bounded(self) -> None:
        accounts = [
            {"access_token": _make_fake_jwt(email=f"member{i}@example.com", account_id=f"group-{i}", sub=str(i)),
             "refresh_token": f"dummy-{i}"}
            for i in range(4)
        ]
        with (
            patch.object(virtual_providers, "sync_virtual_providers", wraps=virtual_providers.sync_virtual_providers) as sync,
            patch.object(service, "notify_state_updated") as notify,
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._usage(30)) as fetch,
        ):
            self.assertEqual(service.import_accounts_from_json(accounts)["data"]["added"], 4)
            self.assertEqual(fetch.call_count, 4)
            sync.assert_called_once()
            notify.assert_called_once()
        for i in range(6):
            self.assertTrue(service.rename_account("2", f"renamed-{i}")["ok"])
        self.assertEqual(len(service.load_plugin_state()["registered_seat_ids"]), 4)
        self.assertEqual(len(virtual_providers.sync_virtual_providers()), 4)

    def test_sync_recovers_from_locked_destination_and_missing_source(self) -> None:
        spec = importlib.util.spec_from_file_location("sync_live", REPO_ROOT / "scripts" / "sync_live.py")
        installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(installer)
        home = self.case_dir / "install"
        initial = installer.sync_to_hermes(home)
        path = Path(initial["agent_target"])
        target = Path(initial["desktop_target"]) / "plugin.js"
        originals = {path / rel: f"previous {rel}".encode() for rel in installer.RUNTIME_REL_PATHS}
        originals[target] = b"previous desktop"
        for file, content in originals.items():
            file.write_bytes(content)
        real_replace = os.replace

        def block_desktop(src, dst):
            if Path(dst) == target:
                raise PermissionError("locked")
            return real_replace(src, dst)

        with patch.object(os, "replace", side_effect=block_desktop), self.assertRaises(PermissionError):
            installer.sync_to_hermes(home)
        self.assertEqual({file: file.read_bytes() for file in originals}, originals)
        with patch.object(installer, "RUNTIME_REL_PATHS", (*installer.RUNTIME_REL_PATHS, "missing.py")), self.assertRaises(FileNotFoundError):
            installer.sync_to_hermes(home)
        self.assertEqual({file: file.read_bytes() for file in originals}, originals)
        self.assertEqual(installer.sync_to_hermes(home)["mismatches"], [])
        self.assertEqual(target.read_bytes(), (REPO_ROOT / "desktop" / "plugin.js").read_bytes())

    def test_hermes_plugin_validator_passes_with_zero_errors_and_zero_warnings(self) -> None:
        from hermes_cli.plugin_validate import validate_plugin_dir
        from pm.plugin_declarations import read_python_declaration

        report = validate_plugin_dir(REPO_ROOT)
        self.assertEqual(report.failures, [], f"Validator failures: {report.failures}")
        self.assertEqual(report.warnings, [], f"Validator warnings: {report.warnings}")
        self.assertGreaterEqual(len(report.checks), 16)

        decl = read_python_declaration(REPO_ROOT)
        self.assertFalse(decl.installs_packages)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CodexMultiAccountSuite)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
