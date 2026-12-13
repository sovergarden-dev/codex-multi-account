"""Offline sandboxed acceptance tests for `codex-multi-account`."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
import importlib
import json
import os
import shutil
import sys
import tempfile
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

    def test_humanizes_generic_device_code_label_and_upgrades_stale_seat_slug(self) -> None:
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
        self.assertEqual(acc1["virtual_provider_id"], "codex-alice")
        self.assertEqual(acc2["label"], "bob")
        self.assertEqual(acc2["virtual_provider_id"], "codex-bob")

        rename_res = service.rename_account(id1, "Nguyễn Công Việc")
        self.assertTrue(rename_res["ok"])
        after_rename = service.get_pool_overview(refresh_quota=False)
        renamed = next(a for a in after_rename["accounts"] if a["id"] == id1)
        self.assertEqual(renamed["label"], "Nguyễn Công Việc")
        self.assertEqual(renamed["virtual_provider_id"], "codex-nguyen-cong-viec")

    def test_detects_100_percent_weekly_exhaustion_demotes_leader_and_pauses_seat(self) -> None:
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
        self.assertTrue(ref_res["data"]["leader_rotated"])

        overview = service.get_pool_overview(refresh_quota=False)
        self.assertEqual(overview["summary"]["healthy"], 1)
        self.assertEqual(overview["summary"]["quota_exhausted"], 1)
        self.assertEqual(overview["accounts"][0]["id"], id2)
        self.assertEqual(overview["accounts"][0]["status"], "ok")
        self.assertEqual(overview["accounts"][0]["quota"]["banked_resets"], 2)
        self.assertEqual(overview["accounts"][0]["quota"]["details"], ["Credits balance: $12.50"])

        exhausted_acc = overview["accounts"][1]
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
        self.assertEqual(rearmed_entry.last_error_reason, service.PROACTIVE_QUOTA_REASON)
        self.assertEqual(after_id2.request_count, before_id2.request_count)
        self.assertEqual(after_id2.priority, before_id2.priority)

    def test_expired_quota_reset_window_clears_exhausted_state_automatically(self) -> None:
        id1, _id2 = self._seed_primary_and_secondary()
        self.assertTrue(
            service._persist_benched_entries({
                id1: (service.PROACTIVE_QUOTA_REASON, f"{service.PROACTIVE_QUOTA_MSG_PREFIX}7d)", time.time() - 30),
            })
        )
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
                fetched_at=now_dt,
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

        with patch.object(service, "refresh_quotas", return_value={"ok": True, "data": {}}) as mock_ref:
            service.complete_oauth_login({"id": _id2, "outcome": "added"})
        mock_ref.assert_called_once_with(entry_id=_id2, force=True)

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

        with patch.object(service, "refresh_quotas", return_value={"ok": True, "data": {}}) as mock_refresh:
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

            self.assertEqual(mock_refresh.call_count, 5)

        self.assertEqual(len(load_pool("openai-codex").entries()), 5)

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
