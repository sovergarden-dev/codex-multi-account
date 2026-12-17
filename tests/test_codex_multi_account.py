"""Offline sandboxed acceptance tests for `codex-multi-account`."""

from __future__ import annotations

import base64
from contextlib import contextmanager
import errno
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
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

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
plugin_entry = _ROOT_MOD

availability = importlib.import_module("codex_multi_account_pkg.codex_pool.availability")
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

    def _dashboard_client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        spec = importlib.util.spec_from_file_location("account_test_api", REPO_ROOT / "dashboard" / "plugin_api.py")
        api = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = api
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(api)
        app = FastAPI()
        app.include_router(api.router)
        return api, TestClient(app)

    def test_account_api_never_reinterprets_missing_ids_as_labels_emails_or_slots(self):
        first, second = self._seed_primary_and_secondary()
        stale_id = "cc333fff"
        self.assertTrue(service.rename_account(second, stale_id)["ok"])
        self._refresh(second, self._usage(20, weekly=40, banked=1))
        api, client = self._dashboard_client()
        operations = (
            ("POST", "/promote", {"priority": 0}),
            ("POST", "/park", {}),
            ("POST", "/unpark", {}),
            ("POST", "/reset", {}),
            ("POST", "/redeem-reset", {"force": True}),
            ("POST", "/label", {"label": "Unexpected rename"}),
            ("DELETE", "", None),
        )
        with (
            client,
            patch.object(api._service, "redeem_codex_reset_credit") as redeem,
            patch.object(api._service, "fetch_account_usage") as usage,
        ):
            before = service.load_plugin_state()
            for missing in (stale_id, "2", "bob@example.com"):
                for method, suffix, body in operations:
                    with self.subTest(target=missing, operation=suffix or method):
                        response = client.request(method, f"/accounts/{missing}{suffix}", json=body)
                        self.assertEqual(response.status_code, 400)
                        self.assertEqual(response.json()["detail"], "account_not_found")
            self.assertEqual([(e.id, e.label) for e in load_pool("openai-codex").entries()], [(first, "device_code"), (second, stale_id)])
            self.assertEqual(service.load_plugin_state(), before)
            redeem.assert_not_called()
            usage.assert_not_called()
            self.assertEqual(client.post(f"/accounts/{second}/park").status_code, 200)
            self.assertEqual(service.load_plugin_state()["parked_ids"], [second])
            self.assertEqual(client.post(f"/accounts/{second}/unpark").status_code, 200)
        self.assertIn(second, commands.handle_slash_command(f"park {stale_id}"))
        self.assertIn(second, commands.handle_slash_command("unpark 2"))
        self.assertIn(second, commands.handle_slash_command(f"park {second}"))

    def test_park_confirmation_matches_current_pin_and_last_eligible_account(self):
        first, second = self._seed_primary_and_secondary()
        _, client = self._dashboard_client()
        before = client.get("/state").json()
        seat = before["accounts"][1]["virtual_provider_id"]
        self.assertTrue(service.activate_chat_model(provider=seat, model="gpt-6-luna")["ok"])
        url = f"/accounts/{second}/park"
        self.assertEqual(client.post(url).status_code, 409)
        self.assertTrue(service.park_account(first)["ok"])
        self.assertEqual(client.post(url, json={"confirmations": ["pinned"]}).status_code, 409)
        self.assertEqual(service.load_plugin_state()["parked_ids"], [first])
        reply = client.post(url, json={"confirmations": ["pinned", "last"]})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.json()["summary"]["eligible"], 0)

    def test_activation_rechecks_a_seat_removed_after_registration(self):
        _, second = self._seed_primary_and_secondary()
        _, client = self._dashboard_client()
        view = client.get("/state").json()
        seat = view["accounts"][1]["virtual_provider_id"]
        sync = virtual_providers.sync_virtual_providers

        def sync_then_remove():
            active = sync()
            with patch.object(virtual_providers, "sync_virtual_providers", sync):
                self.assertTrue(service.remove_account(second)["ok"])
            return active

        with patch.object(virtual_providers, "sync_virtual_providers", side_effect=sync_then_remove):
            reply = client.post("/activate-model", json={"provider": seat, "model": "gpt-6-luna"})
        self.assertEqual(reply.status_code, 409)
        self.assertEqual(service.get_pool_overview()["chat_model"]["provider"], view["chat_model"]["provider"])

    def test_stale_arrow_and_legacy_arrow_cannot_move_a_reordered_row(self):
        first, second = self._seed_primary_and_secondary()
        _, client = self._dashboard_client()
        url = f"/accounts/{second}/promote"
        arrow = {"priority": 0, "origin": "arrow"}
        self.assertEqual(client.post(url, json=arrow).status_code, 409)
        arrow["expected_order"] = [first, second]
        self._refresh(second, self._usage(12))
        self.assertEqual(client.post(url, json=arrow).status_code, 200)
        before = service.load_plugin_state()["history"]
        self.assertEqual(client.post(url, json=arrow).status_code, 409)
        self.assertEqual(service.load_plugin_state()["history"], before)
        self.assertEqual([e.id for e in load_pool("openai-codex").entries()], [second, first])

    def test_invalid_command_targets_never_expand_to_the_pool(self):
        self._seed_primary_and_secondary()
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        for row in rows:
            row["model_cooldowns"] = {"small": time.time() + 3600}
        persist_pool_entries("openai-codex", rows)
        with patch.object(service, "fetch_account_usage", return_value=self._usage(40)) as usage:
            for tokens in (["reset", ""], ["reset", " "], ["reset", "2", ""], ["refresh", ""], ["refresh", "--typo"],
                           ["refresh", "1", "2"], ["move", "2", "0"], ["move", "2", "-1"], ["move", "2", "3"]):
                with self.subTest(tokens=tokens):
                    raw = " ".join(f'"{arg}"' for arg in tokens)
                    self.assertTrue(commands.handle_slash_command(raw).startswith("Error"))
                    self.assertTrue(commands.execute_pool_command_tokens(tokens, interactive_cli=True).startswith("Error"))
            usage.assert_not_called()
            entries = load_pool("openai-codex").entries()
            self.assertEqual([e.id for e in entries], [r["id"] for r in rows])
            self.assertTrue(all(e.model_cooldowns for e in entries))
            self.assertIn("2 account", commands.handle_slash_command("reset"))
            commands.handle_slash_command("refresh")
            self.assertEqual(usage.call_count, 2)

    def test_manual_callback_uses_the_pending_browser_session_once(self):
        from urllib.parse import parse_qs, urlsplit
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override

        api, client = self._dashboard_client()
        manager = oauth_flow.OAUTH_MANAGER
        stop = threading.Event()
        received = threading.Event()
        token = _make_fake_jwt(email="member@example.com", account_id="test-workspace", sub="user")

        def exchange(*args, **kwargs):
            received.set()
            stop.wait(8)
            return {"ok": True, "data": {"access_token": token, "refresh_token": "fake"}}

        with (
            client,
            patch.object(oauth_flow, "_bind_loopback_server") as bind,
            patch.object(oauth_flow, "_exchange_code_for_tokens", side_effect=exchange) as send,
            patch.object(api, "complete_oauth_login"),
        ):
            bind.return_value.handle_request.side_effect = lambda: received.wait(0.01)
            started = client.post("/oauth/start", json={"flow": "browser", "label": "Remote"}).json()
            sid = started["session_id"]
            path = "/oauth/" + sid
            auth = parse_qs(urlsplit(started["authorize_url"]).query)
            redirect = auth["redirect_uri"][0]
            state = auth["state"][0]
            value = f"{redirect}?code=simulated-code&state={state}&scope=openid"

            def submit(url):
                reply = client.post(path + "/callback", json={"callback_url": url})
                self.assertNotIn("simulated-code", reply.text)
                self.assertNotIn(state, reply.text)
                return reply

            other = self.case_dir / "other"
            other.mkdir()
            scope = set_hermes_home_override(other)
            try:
                self.assertEqual(submit(value).status_code, 404)
            finally:
                reset_hermes_home_override(scope)
            for url in (
                value.replace("localhost", "example.invalid"), value.replace("1455", "1456"),
                value.replace("/auth/", "/other/"), value.replace(state, "wrong"), value + "&state=other",
                value + "&code=duplicate", value + "#fragment", redirect + "?code=simulated-code",
                value.replace("simulated-code", ""), value.replace("localhost", "user@localhost"),
            ):
                self.assertEqual(submit(url).status_code, 400)
            send.assert_not_called()
            self.assertEqual(client.get(path).json()["status"], "pending")
            try:
                self.assertEqual(submit(value).status_code, 200)
                self.assertTrue(received.wait(4))
                self.assertEqual(submit(value).status_code, 409)
                self.assertNotIn("simulated-code", client.get(path).text)
            finally:
                stop.set()
            final = manager.wait_for_session(sid, 5)
            self.assertEqual(final["status"], "approved")
            self.assertEqual(final["account"]["label"], "Remote")
            self.assertEqual(submit(value).status_code, 409)
            send.assert_called_once()
            self.assertEqual(send.call_args.kwargs["redirect_uri"], redirect)
            self.assertEqual(send.call_args.kwargs["code"], "simulated-code")
            self.assertTrue(send.call_args.kwargs["code_verifier"])

    def test_browser_bind_errors_never_request_device_codes(self) -> None:
        _, client = self._dashboard_client()
        denied = PermissionError(errno.EACCES, "private error")
        denied.winerror = 10013
        cases = [
            (denied, "access_denied", 10013, "denied"),
            (OSError(errno.EADDRINUSE, "private error"), "address_in_use", errno.EADDRINUSE, "in use"),
            (OSError(errno.EADDRNOTAVAIL, "private error"), "unavailable", errno.EADDRNOTAVAIL, "unavailable"),
        ]
        with (
            client,
            patch.object(oauth_flow, "_request_device_code", return_value={"ok": False, "error": "unexpected fallback"}) as device,
        ):
            for failure, reason, code, message in cases:
                with self.subTest(reason=reason), patch.object(oauth_flow, "_bind_loopback_server", side_effect=failure):
                    response = client.post("/oauth/start", json={"flow": "browser", "label": "work"})
                    device.assert_not_called()
                    self.assertEqual(response.status_code, 200)
                    result = response.json()
                    self.assertEqual(result["flow"], "browser")
                    self.assertEqual(result["status"], "error")
                    self.assertEqual(result["callback_error"], {"reason": reason, "port": 1455, "code": code})
                    self.assertIsNone(result["user_code"])
                    self.assertIsNone(result["authorize_url"])
                    self.assertNotIn("private error", response.text)
                    self.assertEqual(client.get("/oauth/" + result["session_id"]).json()["status"], "error")
                    self.assertEqual(oauth_flow.OAUTH_MANAGER.active_sessions(), [])
                    output = commands.handle_slash_command("login --browser")
                    self.assertIn(message, output)
                    self.assertIn(str(code), output)
                    self.assertIn("1455", output)
                    self.assertIn("Device Code", output)
                    device.assert_not_called()
            self.assertEqual(len(load_pool("openai-codex").entries()), 0)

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

    def test_unpark_write_failure_keeps_native_selection_off_before_overview(self):
        from codex_multi_account_pkg.codex_pool import availability

        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(0, weekly=20))
        self.assertTrue(service.park_account(first)["ok"])
        for module, name in ((service, "save_plugin_state"), (availability, "persist_pool_entries")):
            with self.subTest(write=name):
                with patch.object(module, name, side_effect=OSError("write failed")), self.assertRaises(OSError):
                    service.unpark_account(first)
                self.assertEqual(load_pool("openai-codex").select(model="small").id, second)
                self.assertIn(first, service.load_plugin_state()["parked_ids"])
        self.assertTrue(service.unpark_account(first)["ok"])
        self.assertEqual(load_pool("openai-codex").select(model="small").id, first)

    def test_unpark_pool_conflict_and_save_failure_keep_the_account_off_and_report_cleanly(self):
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(0, weekly=20))
        self.assertTrue(service.park_account(first)["ok"])
        read_pool_rows = availability.read_credential_pool

        def rows_after_foreign_rotation(provider):
            return [{**row, "access_token": "rotated"} if row.get("id") == first else row for row in read_pool_rows(provider)]

        faults = {
            "conflict": (
                lambda: patch.object(availability, "read_credential_pool", rows_after_foreign_rotation),
                service.PoolConflict, 409, "The Codex account changed. Refresh and retry.",
            ),
            "save": (
                lambda: patch.object(availability, "persist_pool_entries", return_value=None),
                service.PoolSaveError, 503, "Could not save the Codex account changes.",
            ),
        }
        _, client = self._dashboard_client()
        for name, (fault, error, status, message) in faults.items():
            with self.subTest(fault=name):
                with fault():
                    with self.assertRaises(error):
                        service.unpark_account(first)
                    reply = client.post(f"/accounts/{first}/unpark")
                    self.assertEqual((reply.status_code, reply.json()["detail"]), (status, message))
                    self.assertEqual(commands.handle_slash_command("unpark 1"), f"Error: {message}")
                self.assertIn(first, service.load_plugin_state()["parked_ids"])
                self.assertEqual(load_pool("openai-codex").select(model="small").id, second)
        self.assertTrue(service.unpark_account(first)["ok"])

    def test_park_and_retry_preserve_a_runtime_limit_across_partial_writes(self):
        from codex_multi_account_pkg.codex_pool import availability

        first, _ = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(0, weekly=20))
        deadline = time.time() + 1800
        load_pool("openai-codex").mark_exhausted_and_rotate(
            status_code=429, credential_id=first, failure_reason="rate_limit",
            error_context={"message": "rate limit", "reset_at": deadline},
        )
        save = service.save_plugin_state
        for failure in ("before", "native", "after"):
            with self.subTest(failure=failure):
                if failure == "native":
                    fault = patch.object(availability, "persist_pool_entries", side_effect=OSError("native write"))
                else:
                    writes = [OSError("state write")] if failure == "before" else [None, OSError("state write")]

                    def fail_write(state, writes=writes):
                        error = writes.pop(0)
                        if error:
                            raise error
                        save(state)

                    fault = patch.object(service, "save_plugin_state", side_effect=fail_write)
                with fault, self.assertRaises(OSError):
                    service.park_account(first)
                self.assertEqual(service.get_pool_overview()["summary"]["next_slot"], 2)
                self.assertTrue(service.park_account(first)["ok"])
                self.assertIn(first, service.load_plugin_state()["parked_ids"])
                self.assertAlmostEqual(service.load_plugin_state()["runtime_until"][first], deadline, delta=1)
                with patch.object(service, "save_plugin_state", side_effect=OSError("unpark write")), self.assertRaises(OSError):
                    service.unpark_account(first)
                self.assertTrue(service.unpark_account(first)["ok"])
                self.assertEqual(service.get_pool_overview()["summary"]["next_slot"], 2)
                self.assertAlmostEqual(load_pool("openai-codex").entries()[0].last_error_reset_at, deadline, delta=1)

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

        def _fake_usage(provider: str, *, base_url=None, api_key=None, read_only=False, identity_id=None, on_error=None):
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

    def test_shared_codex_observes_a_move_on_the_next_turn(self):
        from hermes_cli.runtime_provider import resolve_runtime_provider

        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(80, weekly=65))
        self._refresh(second, self._usage(5, weekly=30))
        self.assertTrue(service.set_pool_strategy("fill_first")["ok"])
        _, client = self._dashboard_client()
        ctx = unittest.mock.Mock(plugin_id="hermes_validate_probe_plugin")
        _ROOT_MOD.register(ctx)
        ctx.register_middleware.assert_not_called()

        def turn():
            route = resolve_runtime_provider(requested="openai-codex", target_model="gpt-6-luna")
            self.assertEqual(route["provider"], "openai-codex")
            return route["credential_pool"].current()

        running = turn()
        self.assertEqual(running.id, first)
        move = {"origin": "arrow", "priority": 0, "expected_order": [first, second]}
        with client:
            self.assertEqual(client.post(f"/accounts/{second}/promote", json=move).status_code, 200)
        rows = load_pool("openai-codex").entries()
        self.assertEqual([(e.id, e.request_count) for e in rows], [(second, 0), (first, 1)])
        self.assertEqual(running.id, first)
        self.assertEqual(turn().id, second)
        self.assertEqual(service.get_pool_overview()["accounts"][1]["quota"]["session_used_pct"], 80)

    def test_quota_401_rotates_only_the_rejected_account_and_retries_once(self):
        import httpx

        first, second = self._seed_primary_and_secondary()
        primary, manual = load_pool("openai-codex").entries()
        replacement = _make_fake_jwt(email="bob@example.com", account_id="bbbb2222-2222", sub="user-2", exp_offset_s=7200)
        request = httpx.Request("GET", "https://example.invalid/usage")
        payload = {"rate_limit": {"primary_window": {"used_percent": 24, "limit_window_seconds": 18000}}}
        responses = [httpx.Response(401, request=request), httpx.Response(200, json=payload, request=request)]
        with (
            patch.object(httpx.Client, "get", side_effect=responses) as read,
            patch("hermes_cli.auth.refresh_codex_oauth_pure", return_value={"access_token": replacement, "refresh_token": "new"}) as renew,
        ):
            result = service.refresh_quotas(entry_id=second, force=True)["data"]
        self.assertEqual(result["updated_ids"], [second])
        renew.assert_called_once_with(manual.access_token, manual.refresh_token)
        self.assertEqual([call.kwargs["headers"]["Authorization"] for call in read.call_args_list],
                         ["Bearer " + manual.access_token, "Bearer " + replacement])
        rows = load_pool("openai-codex").entries()
        self.assertEqual(rows[0], primary)
        self.assertEqual(rows[1].access_token, replacement)
        cache = service.load_plugin_state()["quota_cache"]
        self.assertNotIn(first, cache)
        self.assertEqual(cache[second]["session_used_pct"], 24)
        self.assertNotIn(replacement, json.dumps(cache))

    def test_persistent_quota_401_backs_off_and_recovers_without_reordering(self):
        import httpx

        first, second = self._seed_primary_and_secondary()
        self.assertTrue(service.set_pool_strategy("fill_first")["ok"])
        self._refresh(first, self._usage(80, banked=1))
        self._refresh(second, self._usage(5))
        next_key = _make_fake_jwt(email="alice@example.com", account_id="aaaa1111-1111", sub="user-1", exp_offset_s=9000)
        request = httpx.Request("GET", "https://example.invalid/usage")
        with (
            patch.object(httpx.Client, "get", return_value=httpx.Response(401, request=request)) as read,
            patch("hermes_cli.auth.refresh_codex_oauth_pure", return_value={"access_token": next_key, "refresh_token": "next"}) as renew,
            patch.object(service, "redeem_codex_reset_credit") as redeem,
        ):
            failure = service.refresh_quotas(entry_id=first, force=True)["data"]
            self.assertIn("401", failure["errors"][first])
            self.assertEqual(read.call_count, 2)
            summary = service.get_pool_overview()
            row = summary["accounts"][0]
            self.assertEqual(row["status_detail"], "quota_401")
            self.assertFalse(row["eligible"])
            self.assertIsNone(row["virtual_provider_id"])
            self.assertTrue(row["quota"]["uncertain"])
            self.assertEqual(row["quota"]["session_used_pct"], 80)
            self.assertEqual(summary["summary"]["next_slot"], 2)
            self.assertEqual(load_pool("openai-codex").choose(model="gpt-6-luna").id, second)
            self.assertFalse(service.redeem_account_reset(first, force=True)["ok"])
            redeem.assert_not_called()
            with patch("time.time", return_value=time.time() + 120):
                self.assertEqual(service.refresh_quotas(entry_id=first)["data"]["skipped"], 1)
            self.assertEqual(read.call_count, 2)
            service.refresh_quotas(entry_id=first, force=True)
            self.assertEqual(read.call_count, 3)
            renew.assert_called_once()
        self._refresh(first, self._usage(81))
        self.assertEqual(load_pool("openai-codex").choose(model="gpt-6-luna").id, first)
        self.assertEqual(service.get_pool_overview()["summary"]["next_slot"], 1)

    def test_quota_errors_never_rotate_a_borrowed_or_replaced_credential(self):
        import httpx

        first, second = self._seed_primary_and_secondary()
        request = httpx.Request("GET", "https://example.invalid/usage")
        with (
            patch.object(httpx.Client, "get", return_value=httpx.Response(429, request=request)) as read,
            patch("hermes_cli.auth.refresh_codex_oauth_pure") as renew,
        ):
            transient = service.refresh_quotas(entry_id=first, force=True)["data"]
            self.assertEqual(transient["errors"][first], "Usage snapshot unavailable")
            self.assertTrue(service.get_pool_overview()["accounts"][0]["eligible"])
            read.return_value = httpx.Response(401, request=request)
            with patch.object(service, "borrowed_pool_root", return_value=self.case_dir):
                service.refresh_quotas(entry_id=first, force=True)
            renew.assert_not_called()

            def replace_login(*args, **kwargs):
                changed = _make_fake_jwt(email="other@example.com", account_id="other", sub="other")
                rows = load_pool("openai-codex").entries()
                rows[1] = replace(rows[1], access_token=changed, refresh_token="other")
                persist_pool_entries("openai-codex", [e.to_dict() for e in rows])
                return httpx.Response(401, request=request)

            read.side_effect = replace_login
            result = service.refresh_quotas(entry_id=second, force=True)["data"]
            self.assertEqual(result["skipped"], 1)
            self.assertNotIn(second, service.load_plugin_state()["quota_cache"])
            renew.assert_not_called()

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

    def test_move_checks_persisted_order_and_reports_history_failure_separately(self):
        first, second = self._seed_primary_and_secondary()
        _, client = self._dashboard_client()
        client.get("/state")
        pool = load_pool("openai-codex")
        with patch.object(type(pool), "move_entry", return_value=pool.entries()[1]):
            self.assertFalse(service.promote_account(second)["ok"])
        with patch.object(service, "save_plugin_state", side_effect=OSError("history write")):
            response = client.post(f"/accounts/{second}/promote", json={"priority": 0})
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json()["move_result"]["history_saved"])
        self.assertEqual([e.id for e in load_pool("openai-codex").entries()], [second, first])
        self.assertTrue(service.promote_account(second)["ok"])
        self.assertFalse(any("from_slot" in e for e in service.load_plugin_state()["history"]))

    def test_history_records_only_real_moves_and_preserves_legacy_events(self):
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(80, weekly=80))
        self._refresh(second, self._usage(10, weekly=10))
        state = service.load_plugin_state()
        legacy = {"at": time.time(), "kind": "parked", "slot": 2}
        state["history"] = [legacy] * 50
        service.save_plugin_state(state)
        _, client = self._dashboard_client()
        self.assertTrue(service.balance_least_used()["data"]["changed"])
        result = client.post(f"/accounts/{first}/promote", json={"priority": 0, "origin": "arrow", "expected_order": [second, first]})
        self.assertEqual(result.status_code, 200)
        self.assertTrue(service.promote_account(second)["ok"])
        self.assertTrue(service.promote_account(second)["ok"])
        history = service.get_pool_overview()["history"]
        self.assertEqual(len(history), 50)
        self.assertEqual(history[-1], legacy)
        moves = [(e["kind"], e["from_slot"], e["slot"]) for e in history if "from_slot" in e]
        self.assertEqual(moves, [("promote", 2, 1), ("arrow", 2, 1), ("balance", 2, 1)])
        for event in history:
            self.assertLessEqual(event.keys(), {"at", "kind", "slot", "from_slot"})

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

    def test_targeted_refresh_distinguishes_missing_empty_parked_and_all_accounts(self):
        first, second = self._seed_primary_and_secondary()
        _, client = self._dashboard_client()
        with client, patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._usage(25)) as fetch:
            for invalid in ("", "  ", "missing"):
                response = client.post("/refresh-quota", json={"entry_id": invalid})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["detail"], "account_not_found")
            fetch.assert_not_called()
            one = client.post("/refresh-quota", json={"entry_id": second}).json()["refresh_result"]
            self.assertEqual(one["updated_ids"], [second])
            fetch.assert_called_once()
            both = client.post("/refresh-quota", json={"entry_id": None}).json()["refresh_result"]
            self.assertEqual(both["updated_ids"], [first, second])
            for key in (first, second):
                self.assertTrue(service.park_account(key)["ok"])
            fetch.reset_mock()
            disabled = client.post("/refresh-quota", json={}).json()["refresh_result"]
            self.assertEqual((disabled["updated"], disabled["skipped"], disabled["in_progress"]), (0, 2, 0))
            fetch.assert_not_called()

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
                concurrent = service.refresh_quotas(entry_id=first, force=True)["data"]
                self.assertEqual((concurrent["updated"], concurrent["in_progress"]), (0, 1))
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

    def test_legacy_settings_and_long_nfc_labels(self):
        for value, expected in (("false", False), (" off ", False), ("on", True), ("unknown", False), (True, True)):
            settings = dict.fromkeys(("auto_promote_least_used", "expose_account_providers", "auto_redeem_reset"), value)
            cfg = {"plugins": {"entries": {service.PLUGIN_ID: {"settings": settings}}}}
            with self.subTest(value=value), patch.object(service, "load_config", return_value=cfg):
                read = service.read_plugin_settings()
                self.assertIs(read["expose_account_providers"], expected)
                self.assertIs(read["auto_promote_least_used"], expected)
                self.assertIs(read["auto_redeem_reset"], value is True)
        identity = jwt_meta.extract_account_identity("")
        for length in (39, 40):
            labels = []
            for _ in range(12):
                label = jwt_meta.suggest_account_label(identity, labels, "a\u0302\u0301" * length)
                labels.append(label)
            self.assertEqual(labels[0], "ấ" * length)
            self.assertEqual(labels[-1], "ấ" * 37 + "-12")
            self.assertEqual(len({jwt_meta.resolve_display_label(x, "", identity) for x in labels}), 12)

    def test_unreadable_state_blocks_reads_writes_and_duplicate_redemption(self):
        ping, first, second = self._ping_setup()
        self._refresh(first, self._usage(100, banked=1))
        ping.pause(True)
        service.rename_account(second, "Keep")
        _, client = self._dashboard_client()
        with patch.object(service, "redeem_codex_reset_credit", return_value=None) as send:
            self.assertFalse(service.redeem_account_reset(first)["ok"])
            self.assertTrue(client.get("/state").json()["reset_pending"])
            path = service._state_file_path()
            original = path.read_bytes()
            read = Path.read_text
            failures = [PermissionError("busy")]

            def fail_once(file, *args, **kwargs):
                if file == path and failures:
                    raise failures.pop()
                return read(file, *args, **kwargs)

            with patch.object(Path, "read_text", fail_once):
                self.assertEqual(client.get("/state").status_code, 503)
                self.assertTrue(client.get("/state").json()["reset_pending"])
            self.assertEqual(path.read_bytes(), original)
            broken_ping = json.loads(original)
            broken_ping["auto_ping"][first]["model"] = 123
            for malformed in (
                b"{", b"[]", b"null", b'{"auto_ping":[]}', b'{"parked_ids":false}', b"\xff",
                b'{"redemption":false}', b'{"seat_slugs":{"id":[]}}', json.dumps(broken_ping).encode(),
            ):
                with self.subTest(raw=malformed):
                    path.write_bytes(malformed)
                    for _ in range(2):
                        self.assertEqual(client.get("/state").status_code, 503)
                    self.assertEqual(client.post(f"/accounts/{first}/redeem-reset", json={}).status_code, 503)
                    self.assertIn("state.json", commands.handle_slash_command("status"))
                    with self.assertRaises(service.StateUnavailable):
                        ping.tick()
                    self.assertEqual(path.read_bytes(), malformed)
            path.write_bytes(original)
            self.assertFalse(service.redeem_account_reset(second)["ok"])
            send.assert_called_once()
        state = service.load_plugin_state()
        self.assertTrue(state["pings_paused"])
        self.assertIn(first, state["auto_ping"])
        self.assertEqual(state["label_overrides"][second], "Keep")
        self.assertEqual(state["redemption"]["status"], "unknown")

    def test_new_profile_and_legacy_state_with_missing_optional_fields(self):
        path = service._state_file_path()
        self.assertFalse(path.exists())
        self.assertEqual(service.load_plugin_state()["auto_ping"], {})
        self.assertFalse(path.exists())
        path.write_text('{"parked_ids":["old"]}', encoding="utf-8-sig")
        state = service.load_plugin_state()
        self.assertEqual(state["parked_ids"], ["old"])
        self.assertEqual(state["redemption"], {})
        self.assertFalse(state["pings_paused"])

    def test_overdue_reset_only_holds_owner_ping_and_still_blocks_another_credit(self):
        ping, other, owner = self._ping_setup()
        self._refresh(owner, self._usage(100, seconds=300, weekly=40, banked=1))
        with (
            patch.object(service, "redeem_codex_reset_credit", return_value=None) as redeem,
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())) as usage,
            patch.object(ping, "send_ping", return_value="answered") as send,
            patch.object(ping, "_prepared_token", side_effect=lambda pool, entry: entry.runtime_api_key),
        ):
            self.assertFalse(service.redeem_account_reset(owner)["ok"])
            self.assertTrue(service.park_account(owner)["ok"])
            now = int(time.time()) + 2
            with patch("time.time", return_value=now):
                ping.tick()
                self.assertEqual(service.load_plugin_state()["auto_ping"][other]["reason"], "reset_pending")
                usage.assert_not_called()
            with patch("time.time", return_value=now + 86401):
                view = service.get_pool_overview()
                self.assertEqual(view["reset_owner_slot"], 2)
                self.assertTrue(view["reset_pending"])
                self.assertEqual(view["accounts"][1]["status"], "parked")
                self.assertFalse(service.redeem_account_reset(other)["ok"])
                self.assertEqual(service.refresh_quotas(force=True)["data"]["updated_ids"], [other])
                ping.tick()
                send.assert_not_called()
            with patch("time.time", return_value=now + 86462):
                ping.tick()
                send.assert_called_once()
                self.assertEqual(usage.call_count, 2)
                self.assertTrue(service.get_pool_overview()["reset_pending"])
                self.assertTrue(service.unpark_account(owner)["ok"])
                self.assertFalse(service.get_pool_overview()["reset_pending"])
            redeem.assert_called_once()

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

    def test_balance_uses_the_same_eligible_accounts_as_the_dashboard_for_every_provider(self):
        first, second = self._seed_primary_and_secondary()
        self.assertTrue(service.set_pool_strategy("fill_first")["ok"])
        self._refresh(first, self._usage(72, weekly=81))
        self._refresh(second, self._usage(10, weekly=5))
        api, client = self._dashboard_client()
        with client, patch.object(virtual_providers, "model_catalog", return_value=(["small"], "hermes")):
            rows = [entry.to_dict() for entry in load_pool("openai-codex").entries()]
            rows[1]["model_cooldowns"] = {"small": time.time() + 600}
            persist_pool_entries("openai-codex", rows)
            for provider in ("external", "codex-alice", "openai-codex"):
                with self.subTest(provider=provider):
                    config = api._service.load_config()
                    config["model"] = {"provider": provider, "default": "other" if provider == "external" else "small"}
                    api._service.save_config(config)
                    data = client.post("/balance", json={}).json()
                    self.assertEqual(data["summary"]["model"], "small")
                    self.assertEqual(data["balance_result"]["id"], first)
                    self.assertEqual([row["id"] for row in data["accounts"]], [first, second])
                    self.assertTrue(data["accounts"][0]["eligible"])
                    self.assertFalse(data["accounts"][1]["eligible"])
                    self.assertIn("already at priority #1", commands.handle_slash_command("balance"))
            self.assertTrue(service.reset_account_cooldown(second, model="small")["ok"])
            self.assertEqual(client.post("/balance", json={}).json()["balance_result"]["id"], second)

    def test_balance_only_uses_verified_shared_windows(self):
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(80, weekly=80))
        self._refresh(second, self._usage(95))
        result = service.balance_least_used()["data"]
        self.assertFalse(result["changed"])
        self.assertEqual(result["id"], first)
        self._refresh(first, self._usage(None, weekly=90))
        decision = service.balance_least_used()["data"]
        self.assertFalse(decision["changed"])
        self.assertEqual(decision["reason"], "incomparable")
        self.assertIn("comparable", commands.handle_slash_command("balance"))
        self.assertEqual([e.id for e in load_pool("openai-codex").entries()], [first, second])
        self.assertIsNone(service.get_pool_overview()["accounts"][0]["quota"]["session_applicable"])
        weekly_only = replace(self._usage(None, weekly=20), raw={
            "rate_limit": {"primary_window": {"limit_window_seconds": 604800}, "secondary_window": None},
        })
        self._refresh(second, weekly_only)
        self.assertIs(service.get_pool_overview()["accounts"][1]["quota"]["session_applicable"], False)
        self.assertEqual(service.balance_least_used()["data"]["id"], second)
        service.remove_account(second)
        self.assertIn("fewer", commands.handle_slash_command("balance"))

    def test_dashboard_reuses_a_single_profile_snapshot_without_usage_requests(self):
        self._seed_primary_and_secondary()
        _, client = self._dashboard_client()
        client.get("/state")
        with (
            patch.object(service, "load_plugin_state", wraps=service.load_plugin_state) as state,
            patch.object(service, "load_pool", wraps=service.load_pool) as pool,
            patch.object(virtual_providers, "model_catalog", wraps=virtual_providers.model_catalog) as models,
            patch.object(service, "load_config", wraps=service.load_config) as config,
            patch.object(service, "fetch_account_usage") as usage,
        ):
            self.assertEqual(client.get("/state").json()["summary"]["enabled"], 2)
            for read in (state, pool, models, config):
                read.assert_called_once()
            usage.assert_not_called()

    def test_unchanged_dashboard_reads_are_quiet_and_rebuild_only_changed_seats(self):
        first, _ = self._seed_primary_and_secondary()
        spec = importlib.util.spec_from_file_location("seat_test_api", REPO_ROOT / "dashboard" / "plugin_api.py")
        api = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = api
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(api)
        api.api_get_state()
        previous = get_provider_profile("codex-alice")
        with (
            patch.object(virtual_providers, "register_provider", wraps=virtual_providers.register_provider) as register,
            patch.object(virtual_providers, "_clear_pointer_rows", wraps=virtual_providers._clear_pointer_rows) as clear,
        ):
            for _ in range(3):
                self.assertEqual(api.api_get_state()["summary"]["enabled"], 2)
            self.assertEqual((register.call_count, clear.call_count), (0, 0))
            service.rename_account(first, "Alpha")
            api.api_get_state()
            self.assertEqual(register.call_count, 1)
            self.assertIn("Alpha", get_provider_profile("codex-alice").display_name)
            self.assertIsNone(previous.resolve_api_key_secret())
            register.reset_mock()
            with patch.object(virtual_providers, "model_catalog", return_value=(["new-model"], "hermes")):
                api.api_get_state()
                api.api_get_state()
                self.assertEqual(register.call_count, 2)
                self.assertEqual(get_provider_profile("codex-bob").static_models, ("new-model",))
            api.api_get_state()
            get_provider_profile("codex-bob").hidden = True
            api.api_get_state()
            self.assertTrue(get_provider_profile("codex-bob").listed())
            self._refresh(first, self._usage(100))
            self.assertFalse(get_provider_profile("codex-alice").listed())
            self._refresh(first, self._usage(20))
            self.assertTrue(get_provider_profile("codex-alice").listed())
            self.assertTrue(service.park_account(first)["ok"])
            data = api.api_get_state()
            self.assertEqual(data["reset_blocked"], "parked")
            self.assertEqual(data["summary"]["enabled"], 1)
            self.assertIn("Auto Reset paused", commands.handle_slash_command("status"))
            self.assertFalse(get_provider_profile("codex-alice").listed())

    def test_cached_seat_cannot_read_quota_with_a_stale_key_after_switching_profiles(self):
        key, _ = self._seed_primary_and_secondary()
        virtual_providers.sync_virtual_providers()
        original = get_provider_profile("codex-alice")
        token = original.resolve_api_key_secret()[0]
        other = self.case_dir / "second"
        other.mkdir()
        with patch.dict(os.environ, {"HERMES_HOME": str(other)}):
            self._seed_primary_and_secondary()
            virtual_providers.sync_virtual_providers()
            self.assertIsNone(original.resolve_api_key_secret())
            self.assertEqual(get_provider_profile("codex-alice").entry_id, key)
        virtual_providers.sync_virtual_providers()
        current = get_provider_profile("codex-alice")
        self.assertTrue(service.park_account(key)["ok"])
        with patch.object(virtual_providers, "fetch_account_usage") as read:
            self.assertIsNone(current.fetch_account_usage(api_key=token))
            read.assert_not_called()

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

    def test_quota_accepts_source_rounding_but_rejects_future_readings(self):
        first, _ = self._seed_primary_and_secondary()
        now = int(time.time()) + 0.0000007152557373
        with patch("time.time", return_value=now):
            for offset in (0, -0.000001, 0.000001, 60):
                with self.subTest(offset=offset):
                    snapshot = self._sample(now + offset)
                    state = service.load_plugin_state()
                    state["quota_cache"][first] = {"fetched_at": snapshot.fetched_at.timestamp(), "session_used_pct": 25}
                    service.save_plugin_state(state)
                    quota = service.get_pool_overview()["accounts"][0]["quota"]
                    if offset <= 0:
                        self.assertFalse(quota["uncertain"])
                        self.assertLessEqual(quota["fetched_at"], now)
                    else:
                        self.assertTrue(quota["uncertain"])
                        self.assertIsNone(quota["fetched_at"])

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
                self._drain_refresh_workers()
        self.assertEqual(len(workers), 2)
        self.assertIs(workers[0], workers[1])
        self.assertFalse(workers[0].is_alive())
        self.assertEqual([e.id for e in load_pool("openai-codex").entries()], [first, second])
        self.assertEqual(service.get_pool_overview()["summary"]["next_slot"], 2)

    def test_reset_recovers_only_before_dispatch_and_holds_unknown_outcomes(self):
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(100, seconds=5400, banked=2))
        save = service.save_plugin_state

        def fail_on(status):
            def write(state):
                if state["redemption"].get("status") == status:
                    raise OSError("interrupted write")
                save(state)
            return patch.object(service, "save_plugin_state", side_effect=write)

        with patch.object(service, "redeem_codex_reset_credit", return_value=None) as send:
            for status in ("preparing", "pending"):
                with fail_on(status), self.assertRaises(OSError):
                    service.redeem_account_reset(first)
                send.assert_not_called()
                self.assertFalse(service.get_pool_overview()["reset_pending"])
            receipt = service.load_plugin_state()["redemption"]
            self.assertEqual(receipt["status"], "preparing")
            with service.try_profile_lock("reset.lock") as acquired:
                self.assertTrue(acquired)
                self.assertTrue(service.get_pool_overview()["reset_pending"])
                self.assertFalse(service.redeem_account_reset(second)["ok"])
            with fail_on("unknown"), self.assertRaises(OSError):
                service.redeem_account_reset(first)
            pending = service.load_plugin_state()["redemption"]
            self.assertEqual(pending["status"], "pending")
            self.assertNotEqual(pending["attempt"], receipt["attempt"])
            with patch("time.time", return_value=time.time() + 181):
                self.assertFalse(service.redeem_account_reset(second)["ok"])
            send.assert_called_once()

    def test_reset_rechecks_the_current_pool_after_preparation(self):
        first, second = self._seed_primary_and_secondary()
        model = "gpt-6-sol"
        self.assertTrue(service.activate_chat_model(model=model)["ok"])
        self.assertTrue(service.update_plugin_settings({"auto_redeem_reset": True})["ok"])
        prepare = service._prepare_entry_token

        def set_model(value):
            config = service.load_config()
            config["model"]["default"] = value
            service.save_config(config)

        def during_preparation(change):
            def prepare_then_change(pool, entry):
                result = prepare(pool, entry)
                change()
                return result

            return patch.object(service, "_prepare_entry_token", side_effect=prepare_then_change)

        def replace_receipt():
            state = service.load_plugin_state()
            state["redemption"]["attempt"] = "other"
            service.save_plugin_state(state)

        with patch.object(service, "redeem_codex_reset_credit") as send:
            for name, change in (
                ("pause", lambda: service.park_account(first)),
                ("disable", lambda: service.update_plugin_settings({"auto_redeem_reset": False})),
                ("model", lambda: set_model("gpt-6-luna")),
                ("recovery", lambda: self._refresh(second, self._usage(20))),
                ("credit", lambda: self._refresh(first, self._usage(100, banked=0))),
                ("priority", lambda: service.promote_account(second)),
            ):
                with self.subTest(change=name):
                    for key in (first, second):
                        self._refresh(key, self._usage(100, banked=1))
                    with during_preparation(change) as preparing:
                        result = service.redeem_account_reset(first, automatic_model=model)
                    preparing.assert_called_once()
                    self.assertFalse(result["ok"])
                    self.assertEqual(service.load_plugin_state()["redemption"], {})
                    send.assert_not_called()
                    self.assertTrue(service.unpark_account(first)["ok"])
                    self.assertTrue(service.update_plugin_settings({"auto_redeem_reset": True})["ok"])
                    set_model(model)

            with patch.object(service, "_prepare_entry_token", side_effect=OSError("interrupted preparation")):
                self.assertFalse(service.redeem_account_reset(first)["ok"])
            self.assertEqual(service.load_plugin_state()["redemption"], {})
            send.assert_not_called()

            for target, change in ((second, lambda: service.remove_account(second)), (first, replace_receipt)):
                with during_preparation(change) as preparing:
                    self.assertFalse(service.redeem_account_reset(target)["ok"])
                preparing.assert_called_once()
                send.assert_not_called()
            self.assertEqual(service.load_plugin_state()["redemption"]["attempt"], "other")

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

        def _post_redeem_usage(provider: str, *, base_url=None, api_key=None, read_only=False, identity_id=None, on_error=None):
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

    def test_concurrent_settings_and_strategy_updates_keep_both_fields(self):
        self._seed_primary_and_secondary()

        def update(fields, gate):
            gate.wait(timeout=10)
            return service.update_plugin_settings(fields)

        for left, right in (({"ui_language": "en"}, {"quota_refresh_minutes": 30}), ({"quota_refresh_minutes": 30}, {"ui_language": "en"})):
            self.assertTrue(service.update_plugin_settings({"ui_language": "vi", "quota_refresh_minutes": 5})["ok"])
            gate = threading.Barrier(2)
            with ThreadPoolExecutor(2) as workers:
                requests = [workers.submit(update, fields, gate) for fields in (left, right)]
                self.assertTrue(all(job.result(timeout=15)["ok"] for job in requests))
            saved = service.read_plugin_settings()
            self.assertEqual((saved["ui_language"], saved["quota_refresh_minutes"]), ("en", 30))
        with ThreadPoolExecutor(2) as workers:
            strategy = workers.submit(service.set_pool_strategy, "round_robin")
            model = workers.submit(service.activate_chat_model, provider="openai-codex", model="gpt-6-sol")
            self.assertTrue(strategy.result(timeout=15)["ok"])
            self.assertTrue(model.result(timeout=15)["ok"])
        view = service.get_pool_overview()
        self.assertEqual(view["strategy"], "round_robin")
        self.assertEqual(view["chat_model"]["model"], "gpt-6-sol")
        self.assertEqual(view["settings"]["ui_language"], "en")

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

        with patch.object(service, "fetch_account_usage", return_value=self._usage(20)) as fetch:
            unpark_res = service.unpark_account(id1)
            fetch.assert_called_once()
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
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(75, weekly=16))
        self._refresh(second, self._usage(None, weekly=13))
        self.assertTrue(service.activate_chat_model(model="gpt-6-sol")["ok"])
        rows = [entry.to_dict() for entry in load_pool("openai-codex").entries()]
        rows[0]["model_cooldowns"] = {"gpt-6-sol": time.time() + 60}
        persist_pool_entries("openai-codex", rows)
        self.assertEqual(service.get_pool_overview()["summary"]["eligible"], 1)
        cli = commands.handle_slash_command("status")
        self.assertIn("1/2 ready", cli)
        self.assertIn("Used 5h:75% 7d:16%", cli)
        self.assertIn("Used 5h:n/a 7d:13%", cli)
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

    def test_sync_validates_the_desktop_marker_before_replacing_either_copy(self):
        spec = importlib.util.spec_from_file_location("sync_live", REPO_ROOT / "scripts" / "sync_live.py")
        installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(installer)
        home = self.case_dir / "marker"
        report = installer.sync_to_hermes(home)
        desktop = Path(report["desktop_target"])
        marker = desktop / ".hermes-package.json"
        self.assertEqual(json.loads(marker.read_text(encoding="utf-8")), {"package": "codex-multi-account"})
        agent = Path(report["agent_target"]) / "plugin.yaml"
        target = desktop / "plugin.js"
        for file in (agent, target):
            file.write_bytes(b"old")
        for bad in (b"{", b"[]", b"{}", b'{"package":"other"}', b"\xff"):
            with self.subTest(bad=bad):
                marker.write_bytes(bad)
                with patch.object(os, "replace", wraps=os.replace) as write, self.assertRaisesRegex(ValueError, "hermes-package"):
                    installer.sync_to_hermes(home)
                write.assert_not_called()
                self.assertEqual(marker.read_bytes(), bad)
                self.assertEqual((agent.read_bytes(), target.read_bytes()), (b"old", b"old"))
        valid = b'{"package":"codex-multi-account","channel":"local"}\n'
        marker.write_bytes(valid)
        self.assertEqual(installer.sync_to_hermes(home)["mismatches"], [])
        self.assertEqual(marker.read_bytes(), valid)
        self.assertEqual(target.read_bytes(), (REPO_ROOT / "desktop" / "plugin.js").read_bytes())
        self.assertEqual(agent.read_bytes(), (REPO_ROOT / "plugin.yaml").read_bytes())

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

    def test_switch_preserves_pin_and_blocks_forced_refresh(self):
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(25, weekly=50))
        self.assertTrue(service.activate_chat_model(provider="codex-alice", model="gpt-6-sol")["ok"])
        with patch.object(service, "notify_state_updated") as notify:
            for _ in range(2):
                self.assertTrue(service.park_account(first)["ok"])
            notify.assert_called_once_with("park")
        view = service.get_pool_overview()
        self.assertFalse(view["accounts"][0]["enabled"])
        self.assertTrue(view["chat_model"]["seat_paused"])
        self.assertEqual(view["summary"]["enabled"], 1)
        self.assertEqual(view["summary"]["next_slot"], 2)
        self.assertEqual(view["summary"]["total"], 2)
        self.assertIn("1/1 ready", commands.handle_slash_command("status"))
        with patch.object(service, "fetch_account_usage", return_value=self._usage(10, weekly=30)) as fetch:
            self.assertEqual(service.refresh_quotas(force=True)["data"]["updated_ids"], [second])
            self.assertEqual(service.refresh_quotas(entry_id=first, force=True)["data"]["updated"], 0)
            fetch.assert_called_once()
        self.assertTrue(service.unpark_account(first)["ok"])
        self.assertEqual(get_provider_profile("codex-alice").entry_id, first)
        self.assertEqual(service.get_pool_overview()["summary"]["next_slot"], 1)

    def _ping_setup(self):
        from codex_multi_account_pkg.codex_pool import auto_ping

        first, second = self._seed_primary_and_secondary()
        self.addCleanup(patch.stopall)
        patch.object(auto_ping, "live_models", return_value=["small"]).start()
        self.assertFalse(auto_ping.configure(first, mode="reset", model="other", consent=True)["ok"])
        self.assertFalse(auto_ping.configure(first, mode="reset", model="small", consent=False)["ok"])
        self.assertTrue(auto_ping.configure(first, mode="reset", model="small", consent=True)["ok"])
        return auto_ping, first, second

    def _sample(self, now, used=0, weekly=30, length=18000):
        stamp = datetime.fromtimestamp(now, UTC)
        usage = self._usage(used, weekly=weekly)
        raw = {"rate_limit": {"primary_window": {"limit_window_seconds": length}, "secondary_window": {"limit_window_seconds": 604800}}}
        windows = tuple(
            replace(w, reset_at=stamp + timedelta(seconds=length if w.label == "Session" else 604800))
            for w in usage.windows
        )
        return replace(usage, fetched_at=stamp, windows=windows, raw=raw)

    def _sample_resetting_in(self, now, used, weekly, seconds):
        sample = self._sample(now, used, weekly)
        reset = datetime.fromtimestamp(now + seconds, UTC)
        return replace(sample, windows=tuple(replace(w, reset_at=reset) if w.label == "Session" else w for w in sample.windows))

    def test_ping_retries_only_the_failed_account_and_stops_on_shared_write_failure(self):
        ping, first, second = self._ping_setup()
        self.assertTrue(ping.configure(second, mode="reset", model="small")["ok"])
        base = int(time.time()) + 1
        prepare = ping._prepared_token

        def fail_first(pool, entry):
            if entry.id == first:
                raise OSError("one account")
            return prepare(pool, entry)

        with (
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())),
            patch.object(ping, "send_ping", return_value="answered") as send,
            patch.object(ping, "_prepared_token", side_effect=fail_first),
        ):
            with patch.object(service, "save_plugin_state", side_effect=OSError("shared state")), self.assertRaises(OSError):
                ping.tick()
            send.assert_not_called()
            with self.assertLogs(ping.logger, level="WARNING") as logged:
                for elapsed in (0, 15, 30, 61, 75):
                    with patch("time.time", return_value=base + elapsed):
                        ping.tick()
            self.assertEqual(len(logged.records), 1)
            configs = service.load_plugin_state()["auto_ping"]
            self.assertEqual(configs[first]["reason"], "preparation_failed")
            self.assertGreater(configs[first]["next"], base + 75)
            self.assertNotIn("last", configs[first])
            self.assertEqual(configs[second]["count"], 1)
            send.assert_called_once_with(load_pool("openai-codex").entries()[1].runtime_api_key, "small")

        with (
            patch("time.time", return_value=base + 901),
            patch.object(service, "fetch_account_usage", return_value=self._sample(base + 901)),
            patch.object(ping, "_observe", side_effect=ValueError("bad window")),
            patch.object(ping, "send_ping") as send,
            self.assertLogs(ping.logger, level="WARNING") as logged,
        ):
            ping.tick()
            send.assert_not_called()
        self.assertEqual(len(logged.records), 1)
        configs = service.load_plugin_state()["auto_ping"]
        self.assertGreater(configs[first]["next"], base + 901)
        self.assertNotIn("last", configs[first])
        self.assertNotIn("verify", configs[second])

    def test_ping_requires_two_idle_samples_and_checks_the_stream(self):
        ping, first, second = self._ping_setup()
        now = int(time.time()) + 1
        token = load_pool("openai-codex").entries()[0].access_token
        with (
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())),
            patch.object(ping, "send_ping", return_value="answered") as send,
            patch.object(service, "redeem_codex_reset_credit") as redeem,
        ):
            with patch("time.time", return_value=now):
                ping.tick()
                send.assert_not_called()
            with patch("time.time", return_value=now + 61):
                ping.tick()
                ping.tick()
                send.assert_called_once_with(token, "small")
                self.assertEqual(service.get_pool_overview()["accounts"][0]["auto_ping"]["today"], 1)
                self.assertTrue(service.rename_account(first, "One")["ok"])
                self.assertTrue(service.promote_account(second)["ok"])
            with patch("time.time", return_value=now + 500):
                ping.tick()
                send.assert_called_once()
                self.assertEqual(service.get_pool_overview()["accounts"][1]["auto_ping"]["mode"], "reset")
                self.assertEqual([e.id for e in load_pool("openai-codex").entries()], [second, first])
                redeem.assert_not_called()
        self.assertNotIn(token, json.dumps(service.load_plugin_state()))
        completed = 'data: {"type":"response.completed","response":{"status":"completed"}}'
        self.assertEqual(ping.stream_result([completed, ""]), "answered")
        for lines in (['data: {"type":"response.failed"}', "", completed], ["data: [DONE]"], [], ["data: broken"]):
            self.assertNotEqual(ping.stream_result(lines), "answered")

    def test_ping_blocks_unsafe_accounts_and_conflicting_updates(self):
        ping, first, _ = self._ping_setup()
        moment = int(time.time()) + 1
        cases = ((0, 100, 18000, "weekly"), (0, None, 18000, "quota"), (0, 30, 7200, "quota"), (3, 10, 18000, "active"))
        with patch.object(ping, "send_ping") as send:
            for i, (used, weekly, length, reason) in enumerate(cases):
                now = moment + 180 * i
                with patch("time.time", return_value=now - 1):
                    self.assertTrue(ping.configure(first, mode="off")["ok"])
                    self.assertTrue(ping.configure(first, mode="reset", model="small", consent=True)["ok"])
                sample = self._sample(now, used, weekly, length)
                with patch("time.time", return_value=now), patch.object(service, "fetch_account_usage", return_value=sample) as fetch:
                    ping.tick()
                with self.subTest(reason=reason, used=used, weekly=weekly):
                    fetch.assert_called_once()
                    cfg = service.load_plugin_state()["auto_ping"][first]
                    self.assertEqual(cfg["reason"], reason)
                    self.assertGreater(cfg["next"], now)
            with patch.object(ping, "borrowed_pool_root", return_value=self.case_dir):
                self.assertFalse(ping.configure(first, mode="reset", model="small", consent=True)["ok"])
                ping.tick()
            self.assertTrue(service.park_account(first)["ok"])
            with patch.object(service, "fetch_account_usage") as usage:
                ping.tick()
                usage.assert_not_called()
            send.assert_not_called()

    def test_ping_reconciles_stale_forecast_waits_on_fresh_quota_and_preserves_invariants(self):
        ping, key, _ = self._ping_setup()
        base = int(time.time()) + 1
        clock = {"now": base}
        reading = {"sample": (0, 100, 18000)}

        def fetch(*args, **kwargs):
            return self._sample_resetting_in(time.time(), *reading["sample"])

        def refresh(at, *sample):
            clock["now"] = at
            reading["sample"] = sample
            service.refresh_quotas(entry_id=key, force=True)
            return service.load_plugin_state()["auto_ping"][key]

        def tick(at):
            clock["now"] = at
            ping.tick()

        def forecast(**fields):
            state = service.load_plugin_state()
            cfg = {k: v for k, v in state["auto_ping"][key].items() if k != "verify"}
            state["auto_ping"][key] = {**cfg, "reason": "weekly", "next": base + 40000, **fields}
            service.save_plugin_state(state)

        with (
            patch("time.time", side_effect=lambda: clock["now"]),
            patch.object(service, "fetch_account_usage", side_effect=fetch),
            patch.object(ping, "send_ping", return_value="answered") as send,
        ):
            tick(base)
            cfg = service.load_plugin_state()["auto_ping"][key]
            identity = {name: cfg[name] for name in ("generation", "revision", "armed")}
            self.assertEqual((cfg["reason"], cfg["next"]), ("weekly", base + 604800))

            cfg = refresh(base + 600, 100, 16, 2400)
            self.assertEqual((cfg["reason"], cfg["next"]), ("active", base + 3000))
            self.assertEqual({name: cfg[name] for name in identity}, identity)

            cfg = refresh(base + 800, 100, 100, 2400)
            self.assertEqual((cfg["reason"], cfg["next"]), ("active", base + 3000))

            cfg = refresh(base + 1000, 0, 16, 18000)
            self.assertEqual(cfg["next"], base + 1000)
            self.assertNotIn("reason", cfg)
            tick(base + 1000)
            send.assert_not_called()
            tick(base + 1061)
            send.assert_called_once()

            now = base + 2000
            forecast(last=now - 3600)
            cfg = refresh(now, 0, 16, 18000)
            self.assertEqual((cfg["reason"], cfg["next"]), ("interval", cfg["last"] + ping.WINDOW))

            forecast(last=now - 100000)
            state = service.load_plugin_state()
            state["redemption"] = {"id": key, "at": now + 70, "until": now + 3600, "status": "reset"}
            service.save_plugin_state(state)
            cfg = refresh(now + 100, 0, 16, 18000)
            self.assertEqual((cfg["reason"], cfg["next"]), ("reset_pending", now + 190))

            state = service.load_plugin_state()
            state["redemption"] = {}
            service.save_plugin_state(state)
            refresh(now + 100, 0, 16, 18000)
            forecast(last=now - 100000)
            entry = load_pool("openai-codex").entries()[0]
            stale = {"fetched_at": service.load_plugin_state()["auto_ping"][key]["armed"] - 1}
            cases = (
                ("control", {}, {}, {}, True),
                ("paused", {}, {"pings_paused": True}, {}, False),
                ("verifying", {"verify": True}, {}, {}, False),
                ("other owner", {"owner": "another-owner"}, {}, {}, False),
                ("schedule", {"mode": "schedule"}, {}, {}, False),
                ("parked", {}, {"parked_ids": [key]}, {}, False),
                ("stale quota", {}, {}, stale, False),
            )
            for name, cfg_change, state_change, quota_change, moves in cases:
                with self.subTest(case=name):
                    state = service.load_plugin_state()
                    state["auto_ping"][key].update(cfg_change)
                    state.update(state_change)
                    before = dict(state["auto_ping"][key])
                    ping.on_usage(state, entry, {}, {**state["quota_cache"][key], **quota_change})
                    self.assertEqual(state["auto_ping"][key] != before, moves)

    def test_ping_failed_attempt_stays_unconfirmed_while_an_answered_one_confirms(self):
        ping, key, _ = self._ping_setup()
        clock = {"now": int(time.time()) + 100}
        entry = load_pool("openai-codex").entries()[0]
        with (
            patch("time.time", side_effect=lambda: clock["now"]),
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample_resetting_in(time.time(), 5, 30, 17940)),
        ):
            for result, confirmed in (("failed", False), ("answered", True)):
                with self.subTest(result=result):
                    sent = clock["now"] - 60
                    state = service.load_plugin_state()
                    state["auto_ping"][key].update(
                        last=sent, result=result, confirmed=False, sent_requests=entry.request_count, verify=True,
                    )
                    service.save_plugin_state(state)
                    service.refresh_quotas(entry_id=key, force=True)
                    self.assertEqual(service.load_plugin_state()["auto_ping"][key]["confirmed"], confirmed)
                    clock["now"] += 1000

    def test_ping_logs_allowlisted_failure_diagnostics_without_leaking_secrets(self):
        ping, key, _ = self._ping_setup()
        token = load_pool("openai-codex").entries()[0].access_token
        hostile = 'data: {"type":"response.failed","error":{"code":"sk-live-SECRET","message":"leak user@example.com"}}'
        cases = (
            (429, [], "limited", ("Auto-ping limited", "stage=http", "http=429")),
            (502, [], "failed", ("Auto-ping failed", "stage=http", "http=502")),
            (401, [], "failed", ("http=401",)),
            (200, ['data: {"type":"response.failed","response":{"error":{"code":"server_error","message":"boom"}}}'], "failed",
             ("stage=sse", "http=200", "event=response.failed", "code=server_error")),
            (200, [hostile], "failed", ("event=response.failed", "code=other")),
            (200, ['data: {"type":"response.incomplete","response":{"incomplete_details":{"reason":"max_output_tokens"}}}'], "failed",
             ("event=response.incomplete", "code=max_output_tokens")),
            (200, ["data: [DONE]"], "unknown", ("Auto-ping unknown", "event=missing_completion", "code=none")),
            (200, ["data: {broken"], "unknown", ("event=invalid_json",)),
        )
        for status, lines, expected, fragments in cases:
            with self.subTest(status=status, lines=lines):
                client = unittest.mock.MagicMock()
                response = client.__enter__.return_value.stream.return_value.__enter__.return_value
                response.status_code = status
                response.iter_lines.return_value = lines
                with patch.object(ping.httpx, "Client", return_value=client), self.assertLogs(ping.logger, level="WARNING") as logged:
                    self.assertEqual(ping.send_ping(token, "small"), expected)
                message = logged.records[0].getMessage()
                self.assertEqual(len(logged.records), 1)
                self.assertRegex(message, r"slot=\? .*elapsed_ms=\d+$")
                for fragment in fragments:
                    self.assertIn(fragment, message)
                for secret in (token, "SECRET", "user@example.com", "boom"):
                    self.assertNotIn(secret, message)

        completed = 'data: {"type":"response.completed","response":{"status":"completed"}}'
        client = unittest.mock.MagicMock()
        response = client.__enter__.return_value.stream.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_lines.return_value = [completed]
        with patch.object(ping.httpx, "Client", return_value=client), self.assertNoLogs(ping.logger, level="WARNING"):
            self.assertEqual(ping.send_ping(token, "small"), "answered")

        base = int(time.time()) + 1
        with (
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())),
            patch.object(ping, "send_ping", side_effect=OSError("lost reply sk-live-SECRET")),
            self.assertLogs(ping.logger, level="WARNING") as logged,
        ):
            for now in (base, base + 61):
                with patch("time.time", return_value=now):
                    ping.tick()
        message = logged.records[0].getMessage()
        self.assertEqual(len(logged.records), 1)
        self.assertRegex(message, r"^Auto-ping response unavailable \(OSError\) slot=1 stage=transport elapsed_ms=\d+$")
        self.assertEqual(service.load_plugin_state()["auto_ping"][key]["result"], "unknown")

    def test_ping_short_request_stays_on_the_selected_account_after_a_429(self):
        ping, first, _ = self._ping_setup()
        now = int(time.time()) + 2
        client = unittest.mock.MagicMock()
        stream = client.__enter__.return_value.stream
        stream.return_value.__enter__.return_value.status_code = 429
        with (
            patch.object(ping.httpx, "Client", return_value=client) as constructor,
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())),
            patch.object(service, "redeem_codex_reset_credit") as redeem,
        ):
            for seconds in (0, 62, 160, 800):
                with patch("time.time", return_value=now + seconds):
                    ping.tick()
            redeem.assert_not_called()
            stream.assert_called_once()
            self.assertFalse(constructor.call_args.kwargs["follow_redirects"])
            self.assertEqual(stream.call_args.args, ("POST", "https://chatgpt.com/backend-api/codex/responses"))
            kwargs = stream.call_args.kwargs
            self.assertEqual(kwargs["headers"]["ChatGPT-Account-ID"], "aaaa1111-1111")
            self.assertEqual(kwargs["json"]["model"], "small")
            self.assertFalse(kwargs["json"]["store"])
            self.assertNotIn("tools", kwargs["json"])
            self.assertEqual(service.load_plugin_state()["auto_ping"][first]["result"], "limited")
            self.assertEqual(load_pool("openai-codex").entries()[0].request_count, 0)

    def test_ping_cancellation_in_flight_and_reactivation_preserve_attempt(self):
        ping, key, _ = self._ping_setup()
        now = int(time.time()) + 2

        def during_request(*args):
            self.assertTrue(service.park_account(key)["ok"])
            return "answered"

        with (
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())),
            patch.object(ping, "send_ping", side_effect=during_request) as send,
        ):
            with patch("time.time", return_value=now):
                ping.tick()
                self.assertTrue(ping.configure(key, mode="off")["ok"])
            with patch("time.time", return_value=now + 61):
                ping.tick()
                self.assertTrue(ping.configure(key, mode="reset", model="small", consent=True)["ok"])
                ping.tick()
                send.assert_not_called()
            with patch("time.time", return_value=now + 122):
                ping.tick()
                self.assertEqual(service.get_pool_overview()["accounts"][0]["status"], "parked")
                self.assertTrue(service.unpark_account(key)["ok"])
                ping.tick()
            with patch("time.time", return_value=now + 200):
                ping.tick()
                send.assert_called_once()
                view = service.get_pool_overview()["accounts"][0]["auto_ping"]
                self.assertEqual(view["result"], "answered")
                self.assertEqual(view["next"], now + 122 + ping.WINDOW)

    def test_repeated_auto_ping_save_preserves_pending_verification_and_only_rearms_changes(self):
        ping, key, _ = self._ping_setup()
        selected = {"mode": "reset", "model": "auto", "expected_model": "small"}
        self.assertTrue(ping.configure(key, **selected)["ok"])
        base = int(time.time()) + 2
        sent = base + 61
        with (
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())) as fetch,
            patch.object(ping, "send_ping", return_value="answered") as send,
        ):
            for now in (base, sent):
                with patch("time.time", return_value=now):
                    ping.tick()
            pending = service.load_plugin_state()["auto_ping"][key]
            self.assertEqual(pending["next"], sent + 60)
            self.assertIs(pending["verify"], True)
            with patch("time.time", return_value=sent + 5), patch.object(service, "notify_state_updated") as notify:
                for _ in range(2):
                    self.assertTrue(ping.configure(key, **selected)["ok"])
                self.assertEqual(service.load_plugin_state()["auto_ping"][key], pending)
                notify.assert_not_called()
            fetch.reset_mock()
            with patch("time.time", return_value=sent + 60):
                ping.tick()
                fetch.assert_called_once()
                send.assert_called_once()
                self.assertTrue(ping.configure(key, mode="reset", model="small")["ok"])
                manual = service.load_plugin_state()["auto_ping"][key]
            self.assertFalse(manual["auto_selected"])
            self.assertNotEqual(manual["revision"], pending["revision"])
            self.assertEqual((manual["last"], manual["count"]), (sent, 1))
            self.assertNotIn("verify", manual)

    def test_ping_stops_on_usage_change_and_only_confirms_a_new_window(self):
        ping, key, _ = self._ping_setup()
        base = int(time.time()) + 1

        def sample(*args, **kwargs):
            now = time.time()
            if now <= base + 122:
                return self._sample(now)
            snapshot = self._sample(now, used=1)
            return replace(snapshot, windows=tuple(replace(w, reset_at=w.reset_at - timedelta(seconds=61)) for w in snapshot.windows))

        with patch.object(service, "fetch_account_usage", side_effect=sample), patch.object(ping, "send_ping", return_value="answered") as send:
            with patch("time.time", return_value=base):
                ping.tick()
                rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
                rows[0]["request_count"] = 1
                persist_pool_entries("openai-codex", rows)
            with patch("time.time", return_value=base + 61):
                ping.tick()
                send.assert_not_called()
            with patch("time.time", return_value=base + 122):
                ping.tick()
                self.assertFalse(service.load_plugin_state()["auto_ping"][key]["confirmed"])
            with patch("time.time", return_value=base + 183):
                ping.tick()
                self.assertTrue(service.load_plugin_state()["auto_ping"][key]["confirmed"])
                send.assert_called_once()
            rows[0]["access_token"] = rows[1]["access_token"]
            persist_pool_entries("openai-codex", rows)
            self.assertEqual(service.get_pool_overview()["accounts"][0]["auto_ping"]["mode"], "off")
            self.assertNotIn(key, service.load_plugin_state()["auto_ping"])

    def test_zero_percent_ping_needs_two_fixed_post_request_deadlines(self):
        ping, key, _ = self._ping_setup()
        base = int(time.time()) + 1
        sent_at = base + 61

        def reading(*args, **kwargs):
            now = time.time()
            sample = self._sample(now)
            if now <= sent_at:
                return sample
            fixed = datetime.fromtimestamp(sent_at + 18001, UTC)
            return replace(sample, windows=tuple(replace(w, reset_at=fixed) if w.label == "Session" else w for w in sample.windows))

        with patch.object(service, "fetch_account_usage", side_effect=reading) as fetch, patch.object(ping, "send_ping", return_value="answered") as send:
            for now in (base, sent_at, sent_at + 61):
                with patch("time.time", return_value=now):
                    ping.tick()
            self.assertFalse(service.load_plugin_state()["auto_ping"][key]["confirmed"])
            with patch("time.time", return_value=sent_at + 123):
                ping.tick()
                ping.tick()
                view = service.get_pool_overview()
            self.assertTrue(view["accounts"][0]["auto_ping"]["confirmed"])
            self.assertEqual(sum(e["kind"] == "ping_confirmed" for e in view["history"]), 1)
            self.assertEqual(fetch.call_count, 4)
            send.assert_called_once()

    def test_sliding_deadline_does_not_confirm_an_idle_window(self):
        ping, key, _ = self._ping_setup()
        base = int(time.time()) + 1
        with (
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())) as fetch,
            patch.object(ping, "send_ping", return_value="answered") as send,
        ):
            for offset in (0, 61, 122, 184, 245):
                with patch("time.time", return_value=base + offset):
                    ping.tick()
            self.assertFalse(service.load_plugin_state()["auto_ping"][key]["confirmed"])
            self.assertEqual(fetch.call_count, 3)
            send.assert_called_once()

    def test_ping_claim_survives_a_process_exit_and_a_competing_gateway(self):
        import subprocess

        ping, key, _ = self._ping_setup()
        base = int(time.time()) + 2
        with patch("time.time", return_value=base), patch.object(service, "fetch_account_usage", return_value=self._sample(base)):
            ping.tick()
        with patch("time.time", return_value=base + 61):
            self._refresh(key, self._sample(base + 61))
        script = """
import importlib.util,sys,time
from pathlib import Path
from unittest.mock import MagicMock, call, patch
spec = importlib.util.spec_from_file_location("ping_fixture", Path("codex_pool/__init__.py").resolve())
pkg = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = pkg
spec.loader.exec_module(pkg)
from ping_fixture import auto_ping as ping
def block(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        raise AssertionError("Network in offline claim test")
sys.addaudithook(block)
def stop(token, model):
    print("claimed", flush=True)
    raise SystemExit(0)
with patch("time.time", return_value=float(sys.argv[1])), patch.object(ping, "send_ping", side_effect=stop):
    ping.tick()
"""
        command = [sys.executable, "-B", "-c", script, str(base + 61)]
        def check_process():
            return subprocess.run(command, cwd=REPO_ROOT, text=True, capture_output=True, check=True, timeout=45).stdout.count("claimed")

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = [executor.submit(check_process) for _ in range(2)]
            self.assertEqual(sum(task.result() for task in results), 1)
        self.assertEqual(check_process(), 0)
        cfg = service.load_plugin_state()["auto_ping"][key]
        self.assertEqual(cfg["count"], 1)
        self.assertEqual(cfg["result"], "unknown")

    def test_schedule_preview_midnight_dst_and_sleep(self):
        from codex_multi_account_pkg.codex_pool import ping_schedule

        zone = "Asia/Ho_Chi_Minh"
        start = datetime(2026, 12, 12, 23, tzinfo=UTC).timestamp()
        schedule = {"start": "09:30", "count": 3, "timezone": zone, "catch_up": False}
        moments = ping_schedule.upcoming(schedule, start)
        self.assertEqual([datetime.fromtimestamp(ts, ping_schedule.ZoneInfo(zone)).strftime("%H:%M") for ts in moments], ["09:30", "14:30", "19:30"])
        wrap = ping_schedule.upcoming({**schedule, "start": "22:30"}, start + 13 * 3600)
        self.assertEqual([datetime.fromtimestamp(ts, ping_schedule.ZoneInfo(zone)).strftime("%d %H:%M") for ts in wrap], ["13 22:30", "14 03:30", "14 08:30"])
        slot = moments[1]
        cfg = {"schedule": schedule, "armed": start, "slot": slot}
        for catch_up, seconds in ((False, 60), (True, 1800)):
            with self.subTest(catch_up=catch_up):
                schedule["catch_up"] = catch_up
                self.assertFalse(ping_schedule.in_slot(cfg, slot - 1))
                self.assertTrue(ping_schedule.in_slot(cfg, slot))
                self.assertTrue(ping_schedule.in_slot(cfg, slot + seconds - 1))
                self.assertFalse(ping_schedule.in_slot(cfg, slot + seconds))
                self.assertEqual(ping_schedule.target(cfg, slot + seconds - 1), slot)
                self.assertEqual(ping_schedule.target(cfg, slot + seconds), moments[2])
        self.assertEqual(ping_schedule.target({**cfg, "armed": slot + 1}, slot + 70), moments[2])
        self.assertEqual(ping_schedule.target({**cfg, "last_slot": slot}, slot - 1), moments[2])

        ny = {**schedule, "count": 1, "timezone": "America/New_York", "start": "02:30"}
        spring = datetime(2026, 3, 8, tzinfo=UTC)
        self.assertEqual(ping_schedule.upcoming(ny, spring.timestamp()), [datetime(2026, 3, 9, 6, 30, tzinfo=UTC).timestamp()])
        fall = datetime(2026, 11, 1, tzinfo=UTC)
        ny["start"] = "01:30"
        self.assertEqual(ping_schedule.upcoming(ny, fall.timestamp()), [datetime(2026, 11, 1, 5, 30, tzinfo=UTC).timestamp()])
        self.assertEqual(ping_schedule.upcoming(ny, fall.timestamp() + 6 * 3600), [datetime(2026, 11, 2, 6, 30, tzinfo=UTC).timestamp()])

    def test_schedule_preview_tracks_skips_and_five_hour_minimum_after_edits(self):
        ping, key, _ = self._ping_setup()
        slot = (int(time.time()) // 60 + 4) * 60
        schedule = {"start": datetime.fromtimestamp(slot, UTC).strftime("%H:%M"), "count": 3, "timezone": "UTC", "catch_up": True}
        self.assertTrue(ping.configure(key, mode="schedule", model="small", schedule=schedule)["ok"])
        with patch.object(service, "fetch_account_usage", return_value=None), patch("time.time", return_value=slot - 60):
            ping.tick()
        with patch("time.time", return_value=slot - 49):
            self.assertEqual(ping.preview(key, schedule)["data"]["earliest"], slot + 18000)
            changed = {**schedule, "count": 2}
            preview = ping.preview(key, changed)["data"]
            self.assertEqual(preview["earliest"], slot)
            self.assertTrue(ping.configure(key, mode="schedule", model="small", schedule=changed)["ok"])
            self.assertEqual(service.load_plugin_state()["auto_ping"][key]["slot"], slot)
        with (
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())),
            patch.object(ping, "send_ping", return_value="answered") as send,
        ):
            for offset in (-45, 1):
                with patch("time.time", return_value=slot + offset):
                    ping.tick()
            send.assert_called_once()
            with patch("time.time", return_value=slot + 5):
                early = {**schedule, "start": datetime.fromtimestamp(slot + 300, UTC).strftime("%H:%M")}
                proposed = ping.preview(key, early)["data"]
                self.assertEqual(proposed["times"][0], slot + 300)
                self.assertEqual(proposed["earliest"], slot + 18300)
                self.assertEqual(proposed["reason"], "interval")
                self.assertTrue(ping.configure(key, mode="schedule", model="small", schedule=early)["ok"])
                saved = service.load_plugin_state()["auto_ping"][key]
                self.assertEqual(saved["slot"], proposed["earliest"])
                self.assertEqual(saved["next"], slot + 18240)
                self.assertEqual(saved["count"], 1)

    def test_scheduled_ping_preflight_and_pool_pause(self):
        ping, first, second = self._ping_setup()
        slot = (int(time.time()) // 60 + 5) * 60
        schedule = {"start": datetime.fromtimestamp(slot, UTC).strftime("%H:%M"), "count": 3, "timezone": "UTC", "catch_up": True}
        for key in (first, second):
            self.assertTrue(ping.configure(key, mode="schedule", schedule=schedule, model="small", consent=True)["ok"])
        self.assertEqual(service.get_pool_overview()["ping_pool"]["daily_max"], 6)
        with (
            patch.object(ping, "send_ping", return_value="answered") as send,
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())) as usage,
        ):
            with patch("time.time", return_value=slot - 100):
                ping.tick()
                usage.assert_not_called()
            with patch("time.time", return_value=slot - 60):
                ping.tick()
                self.assertEqual(usage.call_count, 2)
                send.assert_not_called()
                self.assertTrue(ping.pause(True)["ok"])
            with patch("time.time", return_value=slot + 2):
                ping.tick()
                self.assertTrue(ping.pause(False)["ok"])
                ping.tick()
                send.assert_not_called()
                self.assertEqual(usage.call_count, 2)
                later = {**schedule, "start": datetime.fromtimestamp(slot + 300, UTC).strftime("%H:%M")}
                self.assertTrue(ping.configure(first, mode="schedule", schedule=later, model="small", consent=True)["ok"])
            for offset in (240, 300, 330, 400):
                with patch("time.time", return_value=slot + offset):
                    ping.tick()
            send.assert_called_once_with(load_pool("openai-codex").entries()[0].access_token, "small")
            self.assertEqual(service.load_plugin_state()["auto_ping"][first]["last_slot"], slot + 300)

    def test_schedule_handles_two_consecutive_slots_even_with_preflight(self):
        ping, key, _ = self._ping_setup()
        start = (int(time.time()) // 60 + 4) * 60
        schedule = {"start": datetime.fromtimestamp(start, UTC).strftime("%H:%M"), "count": 2, "timezone": "UTC", "catch_up": False}
        self.assertTrue(ping.configure(key, mode="schedule", schedule=schedule, model="small", consent=True)["ok"])
        with (
            patch.object(ping, "send_ping", return_value="answered") as send,
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())),
            patch.object(ping, "_prepared_token", side_effect=lambda pool, e: e.runtime_api_key),
        ):
            for offset in (-60, 3, 80, 17940, 18001, 18004):
                with patch("time.time", return_value=start + offset):
                    ping.tick()
            self.assertEqual(send.call_count, 2)

    def test_schedule_rechecks_active_windows_only_with_room_for_two_samples(self):
        ping, key, _ = self._ping_setup()
        slot = (int(time.time()) // 60 + 2) * 60
        start = datetime.fromtimestamp(slot, UTC).strftime("%H:%M")
        entry = load_pool("openai-codex").entries()[0]
        for catch_up, limit in ((True, 1800), (False, 60)):
            schedule = {"start": start, "count": 2, "timezone": "UTC", "catch_up": catch_up}
            with patch("time.time", return_value=slot - 90):
                self.assertTrue(ping.configure(key, mode="schedule", model="small", schedule=schedule)["ok"])
            for delay in (14, 15, 16, 45, 90, limit - 31, limit - 30, limit):
                with self.subTest(delay=delay, catch_up=catch_up), patch("time.time", return_value=slot - 60):
                    cfg = service.load_plugin_state()["auto_ping"][key]
                    quota = {
                        "fetched_at": slot - 60, "session_applicable": True, "weekly_applicable": True,
                        "session_reset_at": slot + delay, "session_used_pct": 20,
                        "weekly_reset_at": slot + 90000, "weekly_used_pct": 10,
                    }
                    self.assertIsNone(ping._check_window(entry, cfg, quota, slot - 60, "fake"))
                    if delay + 30 < limit:
                        self.assertEqual((cfg["slot"], cfg["next"]), (slot, slot + delay))
                    else:
                        self.assertEqual(cfg["slot"], slot + 18000)

    def test_preview_and_save_share_model_changes_and_pause_invalidates_only_workers(self):
        ping, key, _ = self._ping_setup()
        slot = (int(time.time()) // 60 + 4) * 60
        schedule = {"start": datetime.fromtimestamp(slot, UTC).strftime("%H:%M"), "count": 2, "timezone": "UTC", "catch_up": True}
        self.assertTrue(ping.configure(key, mode="schedule", model="small", schedule=schedule)["ok"])
        _, client = self._dashboard_client()
        before = service.load_plugin_state()["auto_ping"][key]
        ping.pause(True)
        ping.pause(False)
        self.assertIsNone(ping._snapshot(key, before["generation"]))
        self.assertEqual(service.load_plugin_state()["auto_ping"][key]["revision"], before["revision"])
        with patch("time.time", return_value=slot + 10), patch.object(ping, "live_models", return_value=["small", "large"]):
            for model, expected in (("small", None), ("auto", "small"), ("large", None)):
                draft = {"model": model, "expected_model": expected, "schedule": schedule}
                preview = client.post("/ping-preview", json={**draft, "entry_id": key}).json()
                current = service.load_plugin_state()["auto_ping"][key]
                response = client.post(f"/accounts/{key}/auto-ping", json={
                    **draft, "mode": "schedule", "expected_revision": current["revision"],
                })
                self.assertEqual(response.status_code, 200)
                saved = service.load_plugin_state()["auto_ping"][key]
                self.assertEqual(preview["earliest"], max(slot + 10, saved["slot"]))
                self.assertEqual(preview["refresh_at"], slot + (1800 if model == "small" else 18000))

    def test_ping_api_rejects_stale_drafts_and_accepts_identical_retries(self):
        first, _ = self._seed_primary_and_secondary()
        api, client = self._dashboard_client()
        url = f"/accounts/{first}/auto-ping"
        with client, patch.object(api._ping, "live_models", return_value=["small"]):
            initial = client.get("/state").json()
            self.assertEqual(initial["diagnostics"]["protocol"], 10)
            self.assertEqual(initial["accounts"][0]["auto_ping"]["revision"], "")
            enable = {"mode": "reset", "model": "small", "expected_revision": ""}
            current = client.post(url, json=enable).json()["accounts"][0]["auto_ping"]
            revision = current["revision"]
            self.assertTrue(revision)
            repeat = client.post(url, json=enable)
            self.assertEqual(repeat.json()["accounts"][0]["auto_ping"]["revision"], revision)
            disable = {"mode": "off", "expected_revision": revision}
            off = client.post(url, json=disable).json()["accounts"][0]["auto_ping"]
            self.assertNotEqual(off["revision"], revision)
            for draft in (enable, {**enable, "expected_revision": revision}, {"mode": "reset", "model": "small"}):
                with self.subTest(draft=draft):
                    stale = client.post(url, json=draft)
                    self.assertEqual(stale.status_code, 409)
                    self.assertEqual(stale.json()["detail"], "ping_changed")
            self.assertEqual(client.post(url, json=disable).json()["accounts"][0]["auto_ping"], off)
            self.assertEqual(client.get("/state").json()["accounts"][0]["auto_ping"]["mode"], "off")

    def test_ping_api_rejects_ambiguous_schedules_and_preserves_disabled_defaults(self):
        first, _ = self._seed_primary_and_secondary()
        api, client = self._dashboard_client()
        schedule = {"start": "09:30", "count": 3, "timezone": "Asia/Ho_Chi_Minh", "catch_up": False}
        url = f"/accounts/{first}/auto-ping"
        with client, patch.object(api._ping, "live_models", return_value=["small"]) as live:
            self.assertEqual(client.get("/state").json()["accounts"][0]["auto_ping"]["mode"], "off")
            for fields in ({"mode": "reset", "schedule": schedule}, {"mode": "schedule"}, {"mode": "off", "schedule": schedule}, {"mode": "schedule", "schedule": {**schedule, "timezone": "../UTC"}}):
                self.assertIn(client.post(url, json={**fields, "model": "small", "consent": True}).status_code, (400, 422))
            live.assert_not_called()
            self.assertEqual(client.post(url, json={"mode": "reset", "model": "small", "consent": "false"}).status_code, 422)
            preview = client.post("/ping-preview", json={"entry_id": first, "schedule": schedule}).json()
            self.assertEqual(len(preview["times"]), 3)
            self.assertEqual(preview["daily_max"], 3)
            catalog = client.get(f"/accounts/{first}/ping-models").json()
            self.assertEqual(catalog["models"], ["small"])
            self.assertEqual(catalog["suggested_model"], "small")
            live.return_value = ["large", "gpt-5.6-terra", "gpt-6-luna", "auto"]
            catalog = client.get(f"/accounts/{first}/ping-models").json()
            self.assertEqual(catalog["suggested_model"], "gpt-6-luna")
            self.assertNotIn("auto", catalog["models"])
            with patch.object(api._ping, "send_ping") as send:
                selected = {"mode": "reset", "model": "auto", "expected_model": "gpt-6-luna"}
                result = client.post(url, json=selected).json()["accounts"][0]["auto_ping"]
                self.assertEqual(result["model"], "gpt-6-luna")
                self.assertTrue(result["auto_selected"])
                live.return_value = ["large"]
                self.assertEqual(client.post(url, json=selected).status_code, 400)
                self.assertEqual(client.get("/state").json()["accounts"][0]["auto_ping"]["model"], "gpt-6-luna")
                live.return_value = []
                self.assertEqual(client.post(url, json={"mode": "reset", "model": "auto"}).status_code, 400)
                live.return_value = ["small"]
                self.assertEqual(client.post(url, json={"mode": "reset", "model": "small", "consent": False}).status_code, 400)
                send.assert_not_called()
            schedule_body = {"mode": "schedule", "model": "small", "consent": True, "schedule": schedule, "expected_revision": result["revision"]}
            data = client.post(url, json=schedule_body).json()
            self.assertEqual(data["accounts"][0]["auto_ping"]["schedule"], schedule)
            saved = service.load_plugin_state()["auto_ping"][first]
            repeat = client.post(url, json=schedule_body)
            self.assertEqual(repeat.status_code, 200)
            self.assertEqual(service.load_plugin_state()["auto_ping"][first], saved)
            later = {**schedule, "start": "10:30"}
            updated = client.post(url, json={**schedule_body, "schedule": later, "expected_revision": saved["revision"]})
            self.assertEqual(updated.json()["accounts"][0]["auto_ping"]["schedule"], later)
            self.assertNotEqual(service.load_plugin_state()["auto_ping"][first]["revision"], saved["revision"])
            self.assertTrue(client.post("/ping-pause", json={"paused": True}).json()["ping_pool"]["paused"])
            self.assertFalse(client.post("/ping-pause", json={"paused": False}).json()["ping_pool"]["paused"])
            latest = client.get("/state").json()["accounts"][0]["auto_ping"]["revision"]
            disabled = client.post(url, json={"mode": "off", "expected_revision": latest})
            self.assertEqual(disabled.json()["accounts"][0]["auto_ping"]["mode"], "off")

    def test_malformed_ping_state_and_blocked_accounts_fail_closed(self):
        ping, key, _ = self._ping_setup()
        cfg = service.load_plugin_state()["auto_ping"][key]
        for changed in ({"model": 123}, {"next": "12345"}, {"consent": 1}, {"last": -1}, {"verify": True}, {"sample": time.time()}):
            self.assertEqual(ping.read_configs({key: {**cfg, **changed}}), {})
        now = int(time.time()) + 2
        with patch.object(ping, "send_ping") as send, patch.object(service, "fetch_account_usage") as usage:
            with patch("time.time", return_value=now), patch.object(oauth_flow.OAUTH_MANAGER, "active_sessions", return_value=[{"status": "pending"}]):
                ping.tick()
                self.assertEqual(service.load_plugin_state()["auto_ping"][key]["reason"], "login")
            with patch("time.time", return_value=now + 901), patch.object(ping, "model_cooldown_until", return_value=now + 999):
                ping.tick()
                self.assertEqual(service.load_plugin_state()["auto_ping"][key]["reason"], "restricted")
            with patch("time.time", return_value=now + 1802), patch.object(service, "_redemption_pending", return_value=True):
                ping.tick()
                self.assertEqual(service.load_plugin_state()["auto_ping"][key]["reason"], "reset_pending")
            rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
            rows[0]["base_url"] = "https://other.example.invalid"
            persist_pool_entries("openai-codex", rows)
            with patch("time.time", return_value=now + 2703):
                ping.tick()
                self.assertEqual(service.load_plugin_state()["auto_ping"][key]["reason"], "endpoint")
            usage.assert_not_called()
            send.assert_not_called()

    def test_ping_uses_the_latest_account_state_before_sending(self):
        ping, key, _ = self._ping_setup()
        now = int(time.time()) + 1
        with (
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())),
            patch.object(ping, "send_ping", return_value="answered") as send,
        ):
            with patch("time.time", return_value=now):
                ping.tick()
            with patch("time.time", return_value=now + 61):
                revision = service.load_plugin_state()["auto_ping"][key]["revision"]
                claim = ping._check(key, revision, lambda: True)
                self.assertIsNotNone(claim)
                self.assertTrue(service.park_account(key)["ok"])
                ping._dispatch(key, revision, *claim, lambda: True)
                send.assert_not_called()
                view = service.get_pool_overview()
                self.assertEqual(view["accounts"][0]["auto_ping"]["today"], 0)
                self.assertFalse(any(e["kind"] == "ping_attempt" for e in view["history"]))
                self.assertTrue(service.unpark_account(key)["ok"])
                ping.tick()
                send.assert_not_called()
            with patch("time.time", return_value=now + 122):
                ping.tick()
                send.assert_called_once()

    def test_new_quota_before_dispatch_rechecks_before_counting_an_uncertain_send(self):
        ping, key, _ = self._ping_setup()
        start = int(time.time()) + 2
        dispatch = ping._dispatch

        def concurrent_read(*args):
            self._refresh(key, self._sample(time.time(), used=1))
            dispatch(*args)

        with (
            patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(time.time())),
            patch.object(ping, "send_ping", side_effect=OSError("lost reply")) as send,
        ):
            with patch("time.time", return_value=start):
                ping.tick()
            with patch("time.time", return_value=start + 61), patch.object(ping, "_dispatch", side_effect=concurrent_read):
                ping.tick()
                send.assert_not_called()
                self.assertEqual(service.get_pool_overview()["accounts"][0]["auto_ping"]["today"], 0)
            with patch("time.time", return_value=start + 91):
                ping.tick()
                send.assert_not_called()
            with patch("time.time", return_value=start + 152):
                ping.tick()
                ping.tick()
                cfg = service.load_plugin_state()["auto_ping"][key]
                self.assertEqual((cfg["count"], cfg["result"]), (1, "unknown"))
                self.assertEqual(cfg["last"], start + 152)
            with patch("time.time", return_value=start + 214):
                ping.tick()
                self.assertEqual(service.load_plugin_state()["auto_ping"][key]["next"], start + 152 + 18000)
                send.assert_called_once()

    def test_gateway_hook_verifies_ownership_and_draining(self):
        from codex_multi_account_pkg.codex_pool import auto_ping
        from gateway import status

        record = {"pid": os.getpid(), "gateway_state": "starting"}
        with patch.object(status, "read_runtime_status", return_value=record), patch.object(status, "get_running_pid", return_value=os.getpid()) as pid:
            self.assertTrue(auto_ping.gateway_process(startup=True))
            self.assertFalse(auto_ping.gateway_process())
            record["gateway_state"] = "running"
            self.assertTrue(auto_ping.gateway_process())
            pid.return_value = os.getpid() + 1
            self.assertFalse(auto_ping.gateway_process())
            pid.return_value = os.getpid()
            record["gateway_state"] = "draining"
            self.assertFalse(auto_ping.gateway_process())

    def test_ping_binds_the_owner_for_an_unscoped_multiplex_gateway(self):
        from agent.secret_scope import current_secret_scope, current_secret_scope_home, reset_multiplex_context, set_multiplex_context

        ping, first, _ = self._ping_setup()
        homes = []

        def usage(*args, **kwargs):
            homes.append(current_secret_scope_home())
            return self._sample(time.time())

        marker = set_multiplex_context(True)
        try:
            with patch.object(service, "fetch_account_usage", side_effect=usage), patch.object(ping, "send_ping", return_value="answered") as send:
                now = int(time.time()) + 1
                for offset in (0, 61):
                    with patch("time.time", return_value=now + offset):
                        ping.tick()
                    self.assertIsNone(current_secret_scope())
                self.assertEqual(homes, [str(self.hermes_home)] * 2)
                send.assert_called_once()
                self.assertEqual(service.load_plugin_state()["auto_ping"][first]["result"], "answered")
        finally:
            reset_multiplex_context(marker)

    def test_ping_worker_is_gateway_scoped_and_stops_on_unload(self):
        from codex_multi_account_pkg.codex_pool import auto_ping

        ctx = unittest.mock.Mock(plugin_id="codex-multi-account")
        ran = threading.Event()
        with patch.object(auto_ping, "tick", side_effect=lambda *a, **kw: ran.set()), patch.object(auto_ping, "gateway_process", return_value=False):
            self.assertIsNone(auto_ping.start_worker(ctx))
            self.assertFalse(ran.is_set())
        with patch.object(auto_ping, "gateway_process", return_value=True), patch.object(auto_ping, "tick", side_effect=lambda *a, **kw: ran.set()):
            worker = auto_ping.start_worker(ctx)
            try:
                self.assertTrue(ran.wait(4))
                self.assertIs(auto_ping.start_worker(ctx), worker)
            finally:
                ctx.on_unload.call_args.args[0]()
                worker.join(4)
            self.assertFalse(worker.is_alive())

    def test_persistent_quota_401_skips_native_probe_and_stays_blocked_past_recheck(self) -> None:
        import httpx

        first, second = self._seed_primary_and_secondary()
        self.assertTrue(service.set_pool_strategy("fill_first")["ok"])
        expiring = _make_fake_jwt(email="alice@example.com", account_id="aaaa1111-1111", sub="user-1", exp_offset_s=-60)
        rotated = _make_fake_jwt(email="alice@example.com", account_id="aaaa1111-1111", sub="user-1", exp_offset_s=-30)
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0]["access_token"] = expiring
        persist_pool_entries("openai-codex", rows)
        self._refresh(first, self._usage(80, banked=1))
        self._refresh(second, self._usage(5))
        base = time.time()
        request = httpx.Request("GET", "https://example.invalid/usage")
        with (
            patch("time.time", return_value=base),
            patch.object(httpx.Client, "get", return_value=httpx.Response(401, request=request)) as read,
            patch("hermes_cli.auth.refresh_codex_oauth_pure", return_value={"access_token": rotated, "refresh_token": "rt-next"}) as renew,
            patch("hermes_cli.auth._probe_codex_quota_restored") as probe,
            patch("hermes_cli.auth._refresh_expired_codex_probe_token") as probe_refresh,
        ):
            failure = service.refresh_quotas(entry_id=first, force=True)["data"]
            self.assertIn("401", failure["errors"][first])
            self.assertEqual(read.call_count, 2)
            renew.assert_called_once()
            paused = load_pool("openai-codex").entries()[0]
            self.assertEqual(paused.last_error_reason, "proactive_window_pause")
            self.assertEqual(paused.failure_reason, "auth")
            self.assertNotIn("quota", str(paused.last_error_message or "").lower())
            self.assertEqual(load_pool("openai-codex").select(model="gpt-6-luna").id, second)
            probe.assert_not_called()
            probe_refresh.assert_not_called()
            service.refresh_quotas(entry_id=first, force=True)
            renew.assert_called_once()
        with (
            patch("time.time", return_value=base + 1805),
            patch("hermes_cli.auth._probe_codex_quota_restored") as probe,
            patch("hermes_cli.auth._refresh_expired_codex_probe_token") as probe_refresh,
        ):
            overview = service.get_pool_overview()
            row = overview["accounts"][0]
            self.assertEqual(row["status"], "dead")
            self.assertEqual(row["status_detail"], "quota_401")
            self.assertFalse(row["eligible"])
            self.assertIsNone(row["virtual_provider_id"])
            self.assertTrue(overview["quota_stale"])
            self.assertEqual(overview["summary"]["next_slot"], 2)
            self.assertEqual(overview["reset_blocked"], "reconnect")
            self.assertEqual(virtual_providers.sync_virtual_providers(), ["codex-bob"])
            self.assertEqual(load_pool("openai-codex").select(model="gpt-6-luna").id, second)
            probe.assert_not_called()
            probe_refresh.assert_not_called()

    def test_external_reauth_and_legacy_records_clear_or_preserve_401_verdict(self) -> None:
        import httpx
        from codex_multi_account_pkg.codex_pool import availability

        first, second = self._seed_primary_and_secondary()
        request = httpx.Request("GET", "https://example.invalid/usage")
        base = time.time()
        with (
            patch("time.time", return_value=base),
            patch.object(httpx.Client, "get", return_value=httpx.Response(401, request=request)),
            patch("hermes_cli.auth.refresh_codex_oauth_pure", side_effect=RuntimeError("503")),
        ):
            service.refresh_quotas(entry_id=first, force=True)
        self.assertEqual(service.get_pool_overview()["accounts"][0]["status_detail"], "quota_401")
        # Refresh-token-only change keeps the 401 verdict on the rejected bearer while allowing one new renewal.
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0]["refresh_token"] = "rt-replaced"
        persist_pool_entries("openai-codex", rows)
        self.assertEqual(service.get_pool_overview()["accounts"][0]["status_detail"], "quota_401")
        with (
            patch("time.time", return_value=base + 5),
            patch.object(httpx.Client, "get", return_value=httpx.Response(401, request=request)),
            patch("hermes_cli.auth.refresh_codex_oauth_pure", side_effect=RuntimeError("503")) as renew_rt,
        ):
            service.refresh_quotas(entry_id=first, force=True)
            renew_rt.assert_called_once()
            self.assertEqual(renew_rt.call_args.args[1], "rt-replaced")
            service.refresh_quotas(entry_id=first, force=True)
            renew_rt.assert_called_once()
        # External Settings / device_code re-auth clears status to None and writes a new access_token.
        fresh_tok = _make_fake_jwt(email="alice@example.com", account_id="aaaa1111-1111", sub="user-1", exp_offset_s=9999)
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update(
            access_token=fresh_tok, refresh_token="rt-fresh", last_status=None, last_status_at=None,
            last_error_code=None, last_error_reason=None, last_error_message=None, last_error_reset_at=None,
        )
        rows[0].pop("failure_reason", None)
        persist_pool_entries("openai-codex", rows)
        with patch("time.time", return_value=base + 10):
            view = service.get_pool_overview()
            self.assertEqual(view["accounts"][0]["status"], "ok")
            self.assertTrue(view["accounts"][0]["eligible"])
            self.assertEqual(view["accounts"][0]["virtual_provider_id"], "codex-alice")
            self.assertIsNone(view["accounts"][0]["quota"]["last_error"])
            self.assertTrue(view["quota_stale"])
            self.assertIsNone(load_pool("openai-codex").entries()[0].last_status)
            with patch.object(service, "fetch_account_usage", return_value=self._usage(15)) as fetch:
                refreshed = service.refresh_quotas(entry_id=first, force=False)["data"]
            self.assertEqual(refreshed["updated_ids"], [first])
            fetch.assert_called_once()
        # Legacy fingerprint-less 401 cache: preserve an owned pause and upgrade metadata; clear when native row is cleared.
        state = service.load_plugin_state()
        state["quota_cache"][first] = {"last_error": availability.QUOTA_AUTH_ERROR, "last_attempt_at": base, "started_at": base}
        service.save_plugin_state(state)
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update(
            last_status="exhausted", last_status_at=base, last_error_code=503,
            last_error_reason="proactive_window_pause", last_error_message=availability.QUOTA_AUTH_ERROR,
            last_error_reset_at=base + 1800,
        )
        rows[0].pop("failure_reason", None)
        persist_pool_entries("openai-codex", rows)
        with patch("time.time", return_value=base + 2000):
            self.assertEqual(service.get_pool_overview()["accounts"][0]["status_detail"], "quota_401")
            upgraded = load_pool("openai-codex").entries()[0]
            self.assertEqual(upgraded.failure_reason, "auth")
            self.assertNotIn("quota", str(upgraded.last_error_message or "").lower())
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update(
            last_status=None, last_status_at=None, last_error_code=None,
            last_error_reason=None, last_error_message=None, last_error_reset_at=None,
            status_cleared_at=base + 2002,
        )
        rows[0].pop("failure_reason", None)
        persist_pool_entries("openai-codex", rows, status_cleared_ids=[first])
        with patch("time.time", return_value=base + 2005):
            cleared_view = service.get_pool_overview()
            self.assertEqual(cleared_view["accounts"][0]["status"], "ok")
            self.assertTrue(cleared_view["quota_stale"])
            self.assertIsNone(load_pool("openai-codex").entries()[0].last_status)
        # Principal/workspace change under the same entry ID invalidates cached quota.
        self._refresh(first, self._usage(100, seconds=3600))
        self.assertEqual(service.get_pool_overview()["accounts"][0]["status"], "quota_exhausted")
        other_principal = _make_fake_jwt(email="carol@example.com", account_id="cccc3333-3333", sub="user-3", exp_offset_s=9999)
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update(access_token=other_principal, refresh_token="rt-carol")
        persist_pool_entries("openai-codex", rows)
        switched = service.get_pool_overview()
        self.assertEqual(switched["accounts"][0]["status"], "ok")
        self.assertIsNone(switched["accounts"][0]["quota"]["session_used_pct"])
        self.assertEqual(load_pool("openai-codex").select(model="gpt-6-luna").id, first)
        self.assertNotEqual(first, second)

    def test_transient_quota_errors_preserve_active_401_verdict(self) -> None:
        import httpx
        from codex_multi_account_pkg.codex_pool import availability

        first, second = self._seed_primary_and_secondary()
        request = httpx.Request("GET", "https://example.invalid/usage")
        with (
            patch.object(httpx.Client, "get", return_value=httpx.Response(401, request=request)),
            patch("hermes_cli.auth.refresh_codex_oauth_pure", side_effect=RuntimeError("offline")) as renew,
        ):
            service.refresh_quotas(entry_id=first, force=True)
            renew.assert_called_once()
        for code in (500, 429):
            with (
                patch.object(httpx.Client, "get", return_value=httpx.Response(code, request=request)),
                patch("hermes_cli.auth.refresh_codex_oauth_pure") as renew_again,
                patch("hermes_cli.auth._probe_codex_quota_restored") as probe,
            ):
                res = service.refresh_quotas(entry_id=first, force=True)["data"]
                self.assertIn(first, res["errors"])
                renew_again.assert_not_called()
                row = service.get_pool_overview()["accounts"][0]
                self.assertEqual(row["status"], "dead")
                self.assertEqual(row["status_detail"], "quota_401")
                self.assertFalse(row["eligible"])
                self.assertEqual(row["quota"]["last_error"], availability.QUOTA_AUTH_ERROR)
                self.assertEqual(load_pool("openai-codex").select(model="gpt-6-luna").id, second)
                probe.assert_not_called()
        self._refresh(first, self._usage(12))
        self.assertEqual(service.get_pool_overview()["accounts"][0]["status"], "ok")

    def test_401_during_runtime_cooldown_preserves_renewal_and_absorbs_failed_refresh_bench(self) -> None:
        import httpx

        first, second = self._seed_primary_and_secondary()
        base = time.time()
        deadline = base + 600
        model_deadline = base + 7200
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0]["model_cooldowns"] = {"gpt-6-sol": model_deadline}
        rows[0]["model_cooldown_kinds"] = {"gpt-6-sol": "window"}
        persist_pool_entries("openai-codex", rows)
        load_pool("openai-codex").mark_exhausted_and_rotate(
            status_code=429, credential_id=first, failure_reason="rate_limit",
            error_context={"message": "rate limit", "reset_at": deadline},
        )
        request = httpx.Request("GET", "https://example.invalid/usage")
        with (
            patch("time.time", return_value=base + 10),
            patch.object(httpx.Client, "get", return_value=httpx.Response(401, request=request)),
            patch("hermes_cli.auth.refresh_codex_oauth_pure") as renew,
        ):
            service.refresh_quotas(entry_id=first, force=True)
            renew.assert_not_called()
            self.assertEqual(service.get_pool_overview()["accounts"][0]["status_detail"], "quota_401")
            self.assertAlmostEqual(service.load_plugin_state()["runtime_until"][first], deadline, delta=1)
        # Recovering via 200 OK while the native 429 is still active restores the remaining 429 cooldown.
        with patch("time.time", return_value=base + 100):
            self._refresh(first, self._usage(20))
            mid = service.get_pool_overview()["accounts"][0]
            self.assertEqual(mid["status"], "exhausted")
            self.assertEqual(mid["status_detail"], "runtime_cooldown")
            live_mid = load_pool("openai-codex").entries()[0]
            self.assertEqual(live_mid.last_error_code, 429)
            self.assertEqual(live_mid.failure_reason, "rate_limit")
        # Trigger 401 during cooldown again, then let cooldown expire and verify renewal still runs once.
        with (
            patch("time.time", return_value=base + 120),
            patch.object(httpx.Client, "get", return_value=httpx.Response(401, request=request)),
            patch("hermes_cli.auth.refresh_codex_oauth_pure") as renew_blocked,
        ):
            service.refresh_quotas(entry_id=first, force=True)
            renew_blocked.assert_not_called()
        with (
            patch("time.time", return_value=base + 700),
            patch.object(httpx.Client, "get", return_value=httpx.Response(401, request=request)),
            patch("hermes_cli.auth.refresh_codex_oauth_pure", side_effect=RuntimeError("503")) as renew_once,
        ):
            service.refresh_quotas(entry_id=first, force=True)
            renew_once.assert_called_once()
            self.assertNotIn(first, service.load_plugin_state()["runtime_until"])
            self.assertEqual(service.get_pool_overview()["accounts"][0]["status_detail"], "quota_401")
        # Manual 200 OK recovery clears the absorbed refresh bench immediately while preserving model_cooldowns.
        with patch("time.time", return_value=base + 710):
            self._refresh(first, self._usage(25))
            recovered = service.get_pool_overview()["accounts"][0]
            self.assertEqual(recovered["status"], "ok")
            live = load_pool("openai-codex").entries()[0]
            self.assertEqual(live.model_cooldowns, {"gpt-6-sol": model_deadline})
            self.assertEqual(load_pool("openai-codex").select(model="gpt-6-luna").id, first)
            self.assertEqual(load_pool("openai-codex").select(model="gpt-6-sol").id, second)

    def test_concurrent_browser_starts_serialize_and_release_listener_before_exchange(self) -> None:
        manager = oauth_flow.OAUTH_MANAGER
        port_lock = threading.Lock()
        port_held = [False]
        close_order: list[str] = []
        exchange_entered = threading.Event()
        release_exchange = threading.Event()
        token = _make_fake_jwt(email="browser@example.com", account_id="br-acct", sub="br-user")

        class _FakeServer:
            def __init__(self, accept):
                self.accept = accept
                self.closed = threading.Event()

            def handle_request(self):
                self.closed.wait(0.02)

            def server_close(self):
                if not self.closed.is_set():
                    self.closed.set()
                    close_order.append("server_close")
                    with port_lock:
                        port_held[0] = False

        def fake_bind(accept):
            bind_wait = threading.Event()
            bind_wait.wait(0.03)
            with port_lock:
                if port_held[0]:
                    raise OSError(errno.EADDRINUSE, "port busy")
                port_held[0] = True
            return _FakeServer(accept)

        def fake_exchange(*args, **kwargs):
            close_order.append("exchange")
            exchange_entered.set()
            release_exchange.wait(8)
            return {"ok": True, "data": {"access_token": token, "refresh_token": "rt-br"}}

        with (
            patch.object(oauth_flow, "_bind_loopback_server", side_effect=fake_bind),
            patch.object(oauth_flow, "_exchange_code_for_tokens", side_effect=fake_exchange),
        ):
            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(manager.start_session, flow="browser", label="One")
                f2 = pool.submit(manager.start_session, flow="browser", label="Two")
                r1, r2 = f1.result(8), f2.result(8)
            self.assertTrue(r1["ok"] and r2["ok"])
            active = manager.active_sessions()
            self.assertEqual(len(active), 1)
            sid = active[0]["session_id"]
            from urllib.parse import parse_qs, urlsplit

            auth = parse_qs(urlsplit(active[0]["authorize_url"]).query)
            callback = f"localhost:1455/auth/callback?code=c123&state={auth['state'][0]}"
            try:
                self.assertEqual(manager.submit_browser_callback(sid, callback), "accepted")
                self.assertTrue(exchange_entered.wait(4))
                self.assertFalse(port_held[0])
                self.assertEqual(close_order[-2:], ["server_close", "exchange"])
                during = manager.get_session(sid)
                self.assertEqual(during["status"], "pending")
                self.assertIsNone(during["authorize_url"])
            finally:
                release_exchange.set()
            done = manager.wait_for_session(sid, 5)
            self.assertEqual(done["status"], "approved")

    def test_accepted_browser_callback_survives_deadline_during_exchange(self) -> None:
        from urllib.parse import parse_qs, urlsplit

        manager = oauth_flow.OAUTH_MANAGER
        now = [1_800_000_000.0]
        unblock_handle = threading.Event()
        handle_entered = threading.Event()
        token = _make_fake_jwt(email="late@example.com", account_id="late-acct", sub="late-user")

        class _DelayedServer:
            def handle_request(self):
                handle_entered.set()
                unblock_handle.wait(8)

            def server_close(self):
                unblock_handle.set()

        def fake_exchange(*args, **kwargs):
            now[0] += 30.0
            return {"ok": True, "data": {"access_token": token, "refresh_token": "rt-late"}}

        with (
            patch("time.time", side_effect=lambda: now[0]),
            patch.object(oauth_flow, "_bind_loopback_server", return_value=_DelayedServer()),
            patch.object(oauth_flow, "_exchange_code_for_tokens", side_effect=fake_exchange) as send,
        ):
            started = manager.start_session(flow="browser", label="Late")["data"]
            sid = started["session_id"]
            self.assertTrue(handle_entered.wait(4))
            auth = parse_qs(urlsplit(started["authorize_url"]).query)
            now[0] += oauth_flow.BROWSER_TIMEOUT_SECONDS - 0.5
            try:
                self.assertEqual(
                    manager.submit_browser_callback(sid, f"http://[::1]:1455/auth/callback?code=ok&state={auth['state'][0]}"),
                    "accepted",
                )
                now[0] += 5.0
            finally:
                unblock_handle.set()
            done = manager.wait_for_session(sid, 5)
            self.assertEqual(done["status"], "approved")
            send.assert_called_once()
            self.assertEqual(len(load_pool("openai-codex").entries()), 1)

    def test_schemeless_loopback_callbacks_and_quiet_cancel_close(self) -> None:
        from urllib.parse import parse_qs, urlsplit

        manager = oauth_flow.OAUTH_MANAGER
        for prefix in ("localhost:1455", "127.0.0.1:1455", "[::1]:1455", "http://[::1]:1455"):
            with self.subTest(prefix=prefix):
                with (
                    patch.object(oauth_flow, "_bind_loopback_server") as bind,
                    patch.object(oauth_flow, "_exchange_code_for_tokens", return_value={"ok": False, "error": "stop"}),
                ):
                    done_wait = threading.Event()
                    bind.return_value.handle_request.side_effect = lambda ev=done_wait: ev.wait(0.01)
                    bind.return_value.server_close.side_effect = done_wait.set
                    started = manager.start_session(flow="browser")["data"]
                    sid = started["session_id"]
                    state = parse_qs(urlsplit(started["authorize_url"]).query)["state"][0]
                    for bad in (
                        f"https://localhost:1455/auth/callback?code=x&state={state}",
                        f"//localhost:1455/auth/callback?code=x&state={state}",
                        f"localhost:1455@evil.invalid/auth/callback?code=x&state={state}",
                        f"user@localhost:1455/auth/callback?code=x&state={state}",
                    ):
                        self.assertEqual(manager.submit_browser_callback(sid, bad), "invalid_callback")
                    self.assertEqual(manager.submit_browser_callback(sid, f"{prefix}/auth/callback?code=ok&state={state}"), "accepted")
                    manager.wait_for_session(sid, 4)
        # Cancelling a browser session whose socket close raises OSError emits no WARNING.
        entered = threading.Event()
        closed = threading.Event()

        class _CancelCloseServer:
            def handle_request(self):
                entered.set()
                closed.wait(4)
                raise OSError(errno.EBADF, "closed")

            def server_close(self):
                closed.set()

        with (
            patch.object(oauth_flow, "_bind_loopback_server", return_value=_CancelCloseServer()),
            self.assertNoLogs(oauth_flow.logger, level="WARNING"),
        ):
            sid = manager.start_session(flow="browser")["data"]["session_id"]
            self.assertTrue(entered.wait(4))
            worker = next(t for t in threading.enumerate() if t.name == "codex-pool-pkce-" + sid)
            self.assertTrue(manager.cancel_session(sid))
            worker.join(4)
            self.assertFalse(worker.is_alive())

    def test_unpark_skips_redundant_state_save_and_persists_runtime_cleanup(self) -> None:
        first, _ = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(20))
        self.assertTrue(service.park_account(first)["ok"])
        with patch.object(service, "save_plugin_state", wraps=service.save_plugin_state) as save:
            self.assertTrue(service.unpark_account(first)["ok"])
            self.assertEqual(save.call_count, 1)
        deadline = time.time() + 1800
        load_pool("openai-codex").mark_exhausted_and_rotate(
            status_code=429, credential_id=first, failure_reason="rate_limit",
            error_context={"message": "rate limit", "reset_at": deadline},
        )
        self.assertTrue(service.park_account(first)["ok"])
        self.assertIn(first, service.load_plugin_state()["runtime_until"])
        with patch.object(service, "save_plugin_state", wraps=service.save_plugin_state) as save:
            self.assertTrue(service.unpark_account(first)["ok"])
            self.assertEqual(save.call_count, 2)
        self.assertNotIn(first, service.load_plugin_state()["runtime_until"])

    def test_credential_pool_compat_supports_legacy_and_main_hermes_shapes(self) -> None:
        ping = importlib.import_module("codex_multi_account_pkg.codex_pool.auto_ping")
        self.assertIs(service.borrowed_pool_root, availability.borrowed_pool_root)
        self.assertIs(ping.borrowed_pool_root, availability.borrowed_pool_root)

        started = 1_700_000_000.0
        transient_entry = PooledCredential.from_dict("openai-codex", {
            "id": "transient-1", "label": "transient", "priority": 0, "source": "manual",
            "auth_type": AUTH_TYPE_OAUTH, "access_token": "tok",
            "last_status": "exhausted", "last_status_at": started, "last_error_code": 429,
            "cooldown_kind": "transient", "transient_strikes": 2,
        })
        self.assertIsNone(availability.borrowed_pool_root("openai-codex"))
        self.assertEqual(availability.runtime_deadline(transient_entry, sole=False), started + 120)

        root_auth = self.case_dir / "root" / "auth.json"
        legacy_pool = SimpleNamespace(
            borrowed_pool_root=lambda provider: root_auth if provider == "openai-codex" else None,
            transient_bench_seconds=lambda strikes: 75 if strikes == 2 else 15,
        )
        with patch.object(availability, "_credential_pool", legacy_pool):
            self.assertEqual(availability.borrowed_pool_root("openai-codex"), root_auth)
            self.assertIsNone(availability.borrowed_pool_root("other"))
            self.assertEqual(availability.runtime_deadline(transient_entry, sole=False), started + 75)

        owned_state = {"owns": False}
        main_pool = SimpleNamespace(
            _profile_owns_pool_provider=lambda provider: owned_state["owns"] and provider == "openai-codex",
            _borrowed_single_use_pool_root=lambda: root_auth,
            _exhausted_ttl=lambda code, *, cooldown_kind=None, transient_strikes=None: 90 if (code, cooldown_kind, transient_strikes) == (429, "transient", 2) else 15,
        )
        with patch.object(availability, "_credential_pool", main_pool):
            self.assertEqual(availability.borrowed_pool_root("openai-codex"), root_auth)
            owned_state["owns"] = True
            self.assertIsNone(availability.borrowed_pool_root("openai-codex"))
            self.assertEqual(availability.runtime_deadline(transient_entry, sole=False), started + 90)

        with patch.object(availability, "_credential_pool", SimpleNamespace()):
            self.assertIsNone(availability.borrowed_pool_root("openai-codex"))
            self.assertEqual(availability.runtime_deadline(transient_entry, sole=False), started + 120)

    def test_runtime_meta_preserves_native_429_and_billing_provenance_across_pauses(self) -> None:
        import httpx
        from hermes_cli.auth_codex import _is_codex_rate_limit_shaped, clear_codex_pool_quota_cooldowns

        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(15))
        self._refresh(second, self._usage(15))
        base = time.time()
        deadline = base + 1800
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted", "last_status_at": base, "last_error_code": 429,
            "last_error_reason": "rate_limit", "last_error_message": "Rate limit reached",
            "last_error_reset_at": deadline, "failure_reason": "rate_limit",
            "cooldown_kind": "transient", "transient_strikes": 2, "transient_at": base - 15,
        })
        persist_pool_entries("openai-codex", rows)

        self.assertTrue(service.park_account(first)["ok"])
        meta = service.load_plugin_state()["runtime_meta"][first]
        self.assertEqual((meta["code"], meta["reason"], meta["message"]), (429, "rate_limit", "Rate limit reached"))
        self.assertEqual((meta["failure_reason"], meta["cooldown_kind"], meta["transient_strikes"]), ("rate_limit", "transient", 2))
        self.assertAlmostEqual(meta["transient_at"], base - 15, delta=0.1)

        self.assertTrue(service.unpark_account(first)["ok"])
        live = load_pool("openai-codex").entries()[0]
        self.assertEqual((live.last_error_code, live.last_error_reason, live.last_error_message), (429, "rate_limit", "Rate limit reached"))
        self.assertEqual((live.extra.get("failure_reason"), live.extra.get("cooldown_kind"), live.extra.get("transient_strikes")), ("rate_limit", "transient", 2))
        self.assertAlmostEqual(live.last_error_reset_at, deadline, delta=1)
        self.assertTrue(_is_codex_rate_limit_shaped(
            live.last_error_code, live.last_error_reason, live.last_error_message, live.extra.get("failure_reason"),
        ))

        request = httpx.Request("GET", "https://example.invalid/usage")
        with (
            patch("time.time", return_value=base + 10),
            patch.object(httpx.Client, "get", return_value=httpx.Response(401, request=request)),
            patch("hermes_cli.auth.refresh_codex_oauth_pure"),
        ):
            service.refresh_quotas(entry_id=first, force=True)
            self.assertEqual(service.get_pool_overview()["accounts"][0]["status_detail"], "quota_401")
            self.assertTrue(service.park_account(first)["ok"])
            self.assertEqual(service.load_plugin_state()["runtime_meta"][first]["code"], 429)
            self.assertTrue(service.unpark_account(first)["ok"])
            self.assertEqual(service.get_pool_overview()["accounts"][0]["status_detail"], "quota_401")
            self.assertEqual(service.load_plugin_state()["runtime_meta"][first]["code"], 429)

        with patch("time.time", return_value=base + 30):
            self._refresh(first, self._usage(15, seconds=600))
            restored = load_pool("openai-codex").entries()[0]
            self.assertEqual((restored.last_error_code, restored.last_error_reason), (429, "rate_limit"))
            self.assertEqual(restored.extra.get("transient_strikes"), 2)

        with patch("time.time", return_value=base + 40):
            self._refresh(first, self._usage(100, seconds=7200))
            paused = service.get_pool_overview()["accounts"][0]
            self.assertEqual(paused["status"], "quota_exhausted")
            self.assertIn(first, service.load_plugin_state()["runtime_meta"])

        with patch("time.time", return_value=base + 50):
            self._refresh(first, self._usage(15, seconds=600))
            reopened = load_pool("openai-codex").entries()[0]
            self.assertEqual((reopened.last_error_code, reopened.last_error_reason), (429, "rate_limit"))
            self.assertEqual(clear_codex_pool_quota_cooldowns(reopened.access_token), 1)
            self.assertEqual(service.get_pool_overview()["accounts"][0]["status"], "ok")

        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted", "last_status_at": base + 60, "last_error_code": 429,
            "last_error_reason": "rate_limit", "last_error_message": "Rate limit reached",
            "last_error_reset_at": base + 360, "failure_reason": "rate_limit",
        })
        rows[1].update({
            "last_status": "exhausted", "last_status_at": base + 60, "last_error_code": 402,
            "last_error_reason": "billing_limit", "last_error_message": "Billing quota reached",
            "last_error_reset_at": base + 3600, "failure_reason": "billing",
            "cooldown_kind": "quota",
        })
        persist_pool_entries("openai-codex", rows)
        with patch("time.time", return_value=base + 70):
            self._refresh(first, self._usage(100, seconds=7200, banked=1))
            self.assertTrue(service.park_account(second)["ok"])
            state = service.load_plugin_state()
            self.assertIn(second, state["runtime_meta"])
            self.assertFalse(availability.clear_held_quota_runtime(state, second))
            self.assertTrue(service.unpark_account(second)["ok"])
            live_second = load_pool("openai-codex").entries()[1]
            self.assertEqual((live_second.last_error_code, live_second.last_error_reason, live_second.extra.get("failure_reason")), (402, "billing_limit", "billing"))
            self.assertNotIn(second, service.load_plugin_state()["runtime_meta"])
            with (
                patch.object(service, "redeem_codex_reset_credit", return_value=SimpleNamespace(
                    status="reset", message="ok", available_count=0, windows_reset=["5h"],
                )),
                patch.object(service, "refresh_quotas"),
            ):
                res = service.redeem_account_reset(first, force=True)
                self.assertTrue(res["ok"])
            after_redeem = service.load_plugin_state()
            self.assertNotIn(first, after_redeem["runtime_meta"])
            self.assertNotIn(first, after_redeem["runtime_until"])
            self.assertEqual(load_pool("openai-codex").entries()[0].last_status, None)

    def test_runtime_meta_legacy_fallback_corruption_principal_mismatch_and_two_phase_write(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(15))
        self._refresh(second, self._usage(15))
        base = time.time()
        future = base + 900
        self._refresh(first, self._usage(15))
        self._refresh(second, self._usage(15))

        self.assertTrue(service.park_account(first)["ok"])
        state = service.load_plugin_state()
        state["runtime_until"] = {first: future}
        state.pop("runtime_meta", None)
        path = service._state_file_path()
        path.write_text(json.dumps({k: v for k, v in state.items() if k != "runtime_meta"}), encoding="utf-8")
        loaded = service.load_plugin_state()
        self.assertEqual(loaded["runtime_meta"], {})
        self.assertEqual(loaded["runtime_until"][first], future)
        self.assertTrue(service.unpark_account(first)["ok"])
        legacy_row = load_pool("openai-codex").entries()[0]
        self.assertEqual((legacy_row.last_error_code, legacy_row.last_error_reason), (503, "runtime_cooldown"))
        load_pool("openai-codex").reset_status(first)

        state = service.load_plugin_state()
        state["runtime_until"] = {first: future}
        state["runtime_meta"] = {
            first: {"until": future + 50, "code": 429, "reason": "rate_limit"},
            "orphan-slot": {"until": future, "code": 429, "reason": "rate_limit"},
        }
        service.save_plugin_state(state)
        self.assertEqual(service.load_plugin_state()["runtime_meta"], {})

        original = path.read_bytes()
        for bad_payload in (
            {"runtime_until": {first: True}},
            {"runtime_meta": []},
            {"runtime_meta": {first: {}}},
            {"runtime_meta": {first: {"until": future, "code": True}}},
            {"runtime_meta": {first: {"until": future, "transient_strikes": -1}}},
        ):
            raw = json.dumps(bad_payload).encode("utf-8")
            path.write_bytes(raw)
            with self.assertRaises(service.StateUnavailable):
                service.load_plugin_state()
            self.assertEqual(path.read_bytes(), raw)
        path.write_bytes(original)

        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted", "last_status_at": base, "last_error_code": 429,
            "last_error_reason": "rate_limit", "last_error_reset_at": future, "failure_reason": "rate_limit",
        })
        persist_pool_entries("openai-codex", rows)
        self.assertTrue(service.park_account(first)["ok"])
        swapped = [e.to_dict() for e in load_pool("openai-codex").entries()]
        swapped[0]["access_token"] = _make_fake_jwt(email="carol@example.com", account_id="acct-carol", sub="sub-carol")
        persist_pool_entries("openai-codex", swapped)
        with patch.object(service, "fetch_account_usage", return_value=self._usage(15)):
            self.assertTrue(service.unpark_account(first)["ok"])
        after_swap = service.load_plugin_state()
        self.assertNotIn(first, after_swap["runtime_until"])
        self.assertNotIn(first, after_swap["runtime_meta"])
        self.assertIsNone(load_pool("openai-codex").entries()[0].last_status)

        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted", "last_status_at": base + 5, "last_error_code": 429,
            "last_error_reason": "rate_limit", "last_error_reset_at": base + 400, "failure_reason": "rate_limit",
        })
        persist_pool_entries("openai-codex", rows)
        state = service.load_plugin_state()
        state["quota_cache"][first] = {"fetched_at": base + 6, "session_used_pct": 100, "session_reset_at": base + 1200}
        with patch.object(availability, "save_pool_changes", side_effect=availability.PoolConflict("race")):
            with self.assertRaises(availability.PoolConflict):
                availability.reconcile_pauses(state, persist_state=service.save_plugin_state)
        persisted = service.load_plugin_state()
        self.assertEqual(persisted["runtime_meta"][first]["code"], 429)
        self.assertAlmostEqual(persisted["runtime_until"][first], base + 400, delta=0.1)

        state = service.load_plugin_state()
        state["quota_cache"][first] = {"fetched_at": base + 6, "session_used_pct": 100, "session_reset_at": base + 1200}
        availability.reconcile_pauses(state, persist_state=service.save_plugin_state)
        service.save_plugin_state(state)
        self.assertEqual(load_pool("openai-codex").entries()[0].last_error_reason, availability.PROACTIVE_QUOTA_REASON)
        state = service.load_plugin_state()
        state["quota_cache"][first] = {"fetched_at": base + 10, "session_used_pct": 10, "session_reset_at": base + 1200}
        service.save_plugin_state(state)
        with patch.object(availability, "save_pool_changes", side_effect=availability.PoolConflict("race")):
            with self.assertRaises(availability.PoolConflict):
                availability.reconcile_pauses(state, persist_state=service.save_plugin_state)
        self.assertIn(first, state["runtime_meta"])
        self.assertIn(first, service.load_plugin_state()["runtime_meta"])

        availability.reconcile_pauses(state, persist_state=service.save_plugin_state)
        service.save_plugin_state(state)
        self.assertEqual(load_pool("openai-codex").entries()[0].last_error_code, 429)
        self.assertNotIn(first, service.load_plugin_state()["runtime_meta"])

        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted", "last_status_at": base + 15, "last_error_code": 429,
            "last_error_reason": "rate_limit", "last_error_reset_at": base + 400, "failure_reason": "rate_limit",
        })
        persist_pool_entries("openai-codex", rows)
        self.assertTrue(service.park_account(first)["ok"])
        self.assertIn(first, service.load_plugin_state()["runtime_meta"])
        load_pool("openai-codex").reset_status(first)
        self.assertTrue(service.unpark_account(first)["ok"])
        self.assertNotIn(first, service.load_plugin_state()["runtime_meta"])

    def test_reserve_floor_boundaries_probe_immunity_virtual_seats_and_reset_isolation(self) -> None:
        from hermes_cli.auth_codex import _is_codex_rate_limit_shaped, clear_codex_pool_quota_cooldowns

        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(89.5, seconds=600, weekly=10, week_seconds=50000, banked=1))
        self._refresh(second, self._usage(10, seconds=600, weekly=10, week_seconds=50000))

        _, client = self._dashboard_client()
        with client:
            for bad_body in (
                {"reserve_5h_pct": 0},
                {"reserve_5h_pct": 100},
                {"reserve_5h_pct": True},
                {"reserve_5h_pct": "10"},
                {"reserve_5h_pct": None},
                {"reserve_7d_enabled": "yes"},
                {"unknown_setting": True},
            ):
                with self.subTest(bad_body=bad_body):
                    self.assertEqual(client.post("/settings", json=bad_body).status_code, 422)
            for bad_dict in (
                {"reserve_5h_pct": 0}, {"reserve_5h_pct": 100}, {"reserve_5h_pct": True}, {"reserve_7d_enabled": "on"},
            ):
                self.assertFalse(service.update_plugin_settings(bad_dict)["ok"])

            res = service.update_plugin_settings({"reserve_5h_enabled": True, "reserve_5h_pct": 10})
            self.assertTrue(res["ok"])
            self.assertEqual(res["data"]["reserve_5h_pct"], 10)
            self.assertEqual(client.get("/state").json()["accounts"][0]["status"], "ok")

            self._refresh(first, self._usage(90.0, seconds=600, weekly=10, week_seconds=50000, banked=1))
            overview = client.get("/state").json()
            acc1 = overview["accounts"][0]
            self.assertEqual((acc1["status"], acc1["status_detail"]), ("quota_reserved", "5h"))
            self.assertEqual(acc1["quota"]["reserved_floor_pct"], 10)
            self.assertEqual(overview["summary"]["quota_reserved"], 1)
            self.assertEqual(overview["summary"]["quota_exhausted"], 0)

            live = load_pool("openai-codex").entries()[0]
            self.assertEqual((live.last_status, live.last_error_code, live.last_error_reason), ("exhausted", 503, "proactive_window_pause"))
            self.assertEqual(live.last_error_message, "Reserve floor reached")
            self.assertIsNone(live.extra.get("failure_reason"))
            self.assertFalse(_is_codex_rate_limit_shaped(
                live.last_error_code, live.last_error_reason, live.last_error_message, live.extra.get("failure_reason"),
            ))
            self.assertEqual(clear_codex_pool_quota_cooldowns(live.access_token), 0)
            self.assertEqual(load_pool("openai-codex").select().id, second)

            seat1, seat2 = acc1["assigned_seat_id"], overview["accounts"][1]["assigned_seat_id"]
            self.assertFalse(get_provider_profile(seat1).listed())
            self.assertTrue(get_provider_profile(seat2).listed())
            self.assertIsNone(get_provider_profile(seat1)._resolve_live_entry())

            self.assertTrue(service.activate_chat_model(provider="openai-codex", model="gpt-6-sol")["ok"])
            self._refresh(second, self._usage(100, seconds=900, weekly=10, week_seconds=50000))
            self.assertTrue(service.update_plugin_settings({"auto_redeem_reset": True})["ok"])
            with patch.object(service, "redeem_codex_reset_credit") as redeem:
                service.maybe_redeem_reset("gpt-6-sol")
                redeem.assert_not_called()
            blocked_view = service.get_pool_overview()
            self.assertIsNone(blocked_view["reset_target"])
            self.assertEqual(blocked_view["reset_blocked"], "quota")

            self.assertTrue(client.post("/settings", json={"reserve_5h_enabled": False}).status_code == 200)
            unpaused_view = client.get("/state").json()
            self.assertEqual(unpaused_view["settings"]["reserve_5h_pct"], 10)
            self.assertFalse(unpaused_view["settings"]["reserve_5h_enabled"])
            self.assertEqual(unpaused_view["accounts"][0]["status"], "ok")
            self.assertIsNone(load_pool("openai-codex").entries()[0].last_status)
            self.assertTrue(get_provider_profile(seat1).listed())

            self.assertTrue(service.update_plugin_settings({
                "reserve_5h_enabled": True, "reserve_5h_pct": 10,
                "reserve_7d_enabled": True, "reserve_7d_pct": 20,
            })["ok"])
            self._refresh(first, self._usage(92, seconds=600, weekly=80, week_seconds=50000))
            both = service.get_pool_overview()
            self.assertEqual((both["accounts"][0]["status"], both["accounts"][0]["status_detail"]), ("quota_reserved", "7d"))
            self.assertEqual(both["accounts"][0]["quota"]["reserved_floor_pct"], 20)
            self.assertGreater(both["accounts"][0]["cooldown_remaining_seconds"], 40000)
            status_text = commands.format_pool_status_text(both)
            self.assertIn("reserve=5h>=10%,7d>=20%", status_text)
            self.assertIn("RESERVED (7d <=20%", status_text)

        base = time.time()
        unbounded = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 92, "session_applicable": True},
            base + 100, reserve={"session": 10, "weekly": None},
        )
        self.assertTrue(unbounded["quota_reserved"])
        self.assertIsNone(unbounded["reserved_remaining"])
        expired = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 92, "session_applicable": True},
            base + 3700, reserve={"session": 10, "weekly": None},
        )
        self.assertFalse(expired["quota_reserved"])

    def test_reserve_floor_with_auto_ping_and_native_429_or_402_precedence(self) -> None:
        from hermes_cli.auth_codex import clear_codex_pool_quota_cooldowns

        ping = importlib.import_module("codex_multi_account_pkg.codex_pool.auto_ping")
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(90, seconds=1200, weekly=80, week_seconds=50000))
        self._refresh(second, self._usage(10, seconds=1200, weekly=10, week_seconds=50000))
        base = time.time()

        self.assertTrue(service.update_plugin_settings({
            "reserve_5h_enabled": True, "reserve_5h_pct": 10,
            "reserve_7d_enabled": True, "reserve_7d_pct": 20,
        })["ok"])
        state = service.load_plugin_state()
        cfg = {"armed": base - 60, "owner": "own", "mode": "reset", "model": "gpt-6-luna"}
        quota = {**state["quota_cache"][first], "session_applicable": True, "weekly_applicable": True}
        self.assertIsNone(ping._blocked(load_pool("openai-codex").entries()[0], state, base, "gpt-6-luna"))
        self.assertEqual(ping._classify_quota(cfg, quota, base, reserve={"session": 10, "weekly": 20})[0], "weekly")
        self.assertEqual(
            ping._classify_quota(cfg, {**quota, "weekly_used_pct": 10}, base, reserve={"session": 10, "weekly": None})[0],
            "active",
        )

        self.assertTrue(service.update_plugin_settings({"reserve_7d_enabled": False})["ok"])
        now_429 = time.time() + 1
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted", "last_status_at": now_429, "last_error_code": 429,
            "last_error_reason": "rate_limit", "last_error_message": "Rate limit reached",
            "last_error_reset_at": now_429 + 7200, "failure_reason": "rate_limit",
            "cooldown_kind": "transient", "transient_strikes": 3, "transient_at": now_429 - 5,
        })
        persist_pool_entries("openai-codex", rows)

        reserved_view = service.get_pool_overview()
        self.assertEqual(reserved_view["accounts"][0]["status"], "quota_reserved")
        live = load_pool("openai-codex").entries()[0]
        self.assertEqual((live.last_error_code, live.last_error_reason, live.last_error_message), (503, "proactive_window_pause", "Reserve floor reached"))
        self.assertEqual(service.load_plugin_state()["runtime_meta"][first]["transient_strikes"], 3)

        self.assertTrue(service.update_plugin_settings({"reserve_5h_enabled": False})["ok"])
        restored = load_pool("openai-codex").entries()[0]
        self.assertEqual((restored.last_error_code, restored.last_error_reason), (429, "rate_limit"))
        self.assertEqual(restored.extra.get("transient_strikes"), 3)

        now_402 = time.time() + 10
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted", "last_status_at": now_402, "last_error_code": 402,
            "last_error_reason": "billing_limit", "last_error_message": "Insufficient billing balance",
            "last_error_reset_at": now_402 + 7200, "failure_reason": "billing",
        })
        persist_pool_entries("openai-codex", rows)
        self.assertTrue(service.update_plugin_settings({"reserve_5h_enabled": True, "reserve_5h_pct": 10})["ok"])
        billing_view = service.get_pool_overview()
        self.assertEqual(billing_view["accounts"][0]["status"], "exhausted")
        self.assertEqual(load_pool("openai-codex").entries()[0].last_error_code, 402)
        self.assertEqual(clear_codex_pool_quota_cooldowns(load_pool("openai-codex").entries()[0].access_token), 0)

        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted", "last_status_at": now_402 + 2, "last_error_code": 402,
            "last_error_reason": "billing_limit", "last_error_message": "Billing quota reached",
            "last_error_reset_at": now_402 + 7200, "failure_reason": "billing",
        })
        persist_pool_entries("openai-codex", rows)
        quota_billing_view = service.get_pool_overview()
        self.assertEqual(quota_billing_view["accounts"][0]["status"], "quota_reserved")
        masked = load_pool("openai-codex").entries()[0]
        self.assertEqual((masked.last_error_code, masked.last_error_reason), (503, "proactive_window_pause"))
        self.assertEqual(clear_codex_pool_quota_cooldowns(masked.access_token), 0)
        self.assertEqual(load_pool("openai-codex").select().id, second)
        self.assertFalse(availability.clear_held_quota_runtime(service.load_plugin_state(), first))

        self.assertTrue(service.update_plugin_settings({"reserve_5h_enabled": False})["ok"])
        restored_402 = load_pool("openai-codex").entries()[0]
        self.assertEqual((restored_402.last_error_code, restored_402.last_error_message, restored_402.failure_reason), (402, "Billing quota reached", "billing"))

    def test_longer_native_cooldown_survives_shorter_reserve_and_natural_marker_expiry(self) -> None:
        first, second = self._seed_primary_and_secondary()
        base = time.time()
        self._refresh(first, self._sample(base, 90, 10, 600))
        self._refresh(second, self._sample(base, 10, 10, 600))

        self.assertTrue(service.update_plugin_settings({"reserve_5h_enabled": True, "reserve_5h_pct": 10})["ok"])
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted", "last_status_at": base + 5, "last_error_code": 429,
            "last_error_reason": "rate_limit", "last_error_message": "Rate limit reached",
            "last_error_reset_at": base + 7200, "failure_reason": "rate_limit",
            "cooldown_kind": "transient", "transient_strikes": 4, "transient_at": base - 5,
        })
        persist_pool_entries("openai-codex", rows)

        with patch("time.time", return_value=base + 10):
            paused = service.get_pool_overview()
            self.assertEqual((paused["accounts"][0]["status"], paused["accounts"][0]["status_detail"]), ("quota_reserved", "5h"))
            live = load_pool("openai-codex").entries()[0]
            self.assertEqual((live.last_error_code, live.last_error_reason), (503, "proactive_window_pause"))
            self.assertGreaterEqual(live.last_error_reset_at, base + 7200)

        with patch("time.time", return_value=base + 601):
            self.assertEqual(load_pool("openai-codex").select().id, second)
            after_reserve = service.get_pool_overview()
            self.assertEqual((after_reserve["accounts"][0]["status"], after_reserve["accounts"][0]["status_detail"]), ("exhausted", "runtime_cooldown"))
            restored = load_pool("openai-codex").entries()[0]
            self.assertEqual((restored.last_error_code, restored.last_error_reason), (429, "rate_limit"))
            self.assertEqual(restored.extra.get("transient_strikes"), 4)
            self.assertNotIn(first, service.load_plugin_state()["runtime_meta"])

        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "ok", "last_status_at": base + 602, "last_error_code": None,
            "last_error_reason": None, "last_error_message": None, "last_error_reset_at": None,
        })
        rows[0].pop("failure_reason", None)
        persist_pool_entries("openai-codex", rows)
        state = service.load_plugin_state()
        state["runtime_until"][first] = base + 7200
        state["runtime_meta"][first] = {
            "until": base + 7200, "code": 429, "reason": "rate_limit", "message": "Rate limit reached", "failure_reason": "rate_limit",
        }
        service.save_plugin_state(state)
        with patch("time.time", return_value=base + 605):
            recovered = service.get_pool_overview()
            self.assertEqual((recovered["accounts"][0]["status"], recovered["accounts"][0]["status_detail"]), ("exhausted", "runtime_cooldown"))
            self.assertEqual(load_pool("openai-codex").entries()[0].last_error_code, 429)

        with patch("time.time", return_value=base + 610):
            self.assertTrue(service.park_account(first)["ok"])
        load_pool("openai-codex").reset_status(first)
        with patch("time.time", return_value=base + 615):
            self.assertTrue(service.unpark_account(first)["ok"])
            self.assertNotIn(first, service.load_plugin_state()["runtime_until"])
            self.assertNotIn(first, service.load_plugin_state()["runtime_meta"])

    def test_partial_snapshot_preserves_reserve_and_refresh_reconciles_after_token_rotation(self) -> None:
        ping = importlib.import_module("codex_multi_account_pkg.codex_pool.auto_ping")
        first, second = self._seed_primary_and_secondary()
        self.assertTrue(service.update_plugin_settings({"reserve_5h_enabled": True, "reserve_5h_pct": 10})["ok"])
        self._refresh(first, self._usage(90, seconds=1200, weekly=20, week_seconds=50000))
        self._refresh(second, self._usage(10, seconds=1200, weekly=10, week_seconds=50000))

        partial = self._usage(None, seconds=None, weekly=25, week_seconds=50000)
        outcome = self._refresh(first, partial)
        self.assertEqual(outcome["errors"][first], "Waiting for a complete quota update")
        self.assertEqual(service.get_pool_overview()["accounts"][0]["status"], "quota_reserved")
        self.assertEqual(load_pool("openai-codex").select().id, second)

        expiring_jwt = _make_fake_jwt(email="alice@example.com", account_id="aaaa1111-1111", sub="user-1", exp_offset_s=30)
        fresh_jwt = _make_fake_jwt(email="alice@example.com", account_id="aaaa1111-1111", sub="user-1", exp_offset_s=3600)
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0]["access_token"] = expiring_jwt
        persist_pool_entries("openai-codex", rows)
        self._refresh(first, self._usage(90, seconds=1200, weekly=20, week_seconds=50000))

        with (
            patch.object(ping, "live_models", return_value=["gpt-6-luna"]),
            patch("hermes_cli.auth.refresh_codex_oauth_pure", return_value={"access_token": fresh_jwt, "refresh_token": "rt-fresh-1"}),
        ):
            cat = ping.catalog(first)
        self.assertTrue(cat["ok"])
        live = load_pool("openai-codex").entries()[0]
        self.assertEqual(live.access_token, fresh_jwt)
        self.assertEqual((live.last_status, live.last_error_code, live.last_error_reason), ("exhausted", 503, "proactive_window_pause"))
        self.assertEqual(load_pool("openai-codex").select().id, second)

    def test_reserve_concurrency_atomic_settings_autoping_dispatch_and_exhausted_dialog_flag(self) -> None:
        ping = importlib.import_module("codex_multi_account_pkg.codex_pool.auto_ping")
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(90, seconds=1200, weekly=80, week_seconds=50000, banked=1))
        self._refresh(second, self._usage(10, seconds=1200, weekly=10, week_seconds=50000))

        state_path = service._state_file_path()
        saved_state = state_path.read_bytes()
        state_path.write_text("{corrupt", encoding="utf-8")
        with self.assertRaises(service.StateUnavailable):
            service.update_plugin_settings({"reserve_5h_enabled": True, "reserve_5h_pct": 25})
        state_path.write_bytes(saved_state)
        self.assertFalse(service.read_plugin_settings()["reserve_5h_enabled"])
        self.assertEqual(service.read_plugin_settings()["reserve_5h_pct"], 10)

        with patch.object(service, "reconcile_pauses", side_effect=availability.PoolSaveError("disk full")):
            with self.assertRaises(availability.PoolSaveError):
                service.update_plugin_settings({"reserve_5h_enabled": True, "reserve_5h_pct": 25})
        self.assertFalse(service.read_plugin_settings()["reserve_5h_enabled"])
        self.assertEqual(service.read_plugin_settings()["reserve_5h_pct"], 10)

        real_locked = service.locked_pool
        flipped = False

        @contextmanager
        def flip_before_reconcile():
            nonlocal flipped
            if not flipped:
                flipped = True
                service.update_plugin_settings({"reserve_5h_enabled": True, "reserve_5h_pct": 10})
            with real_locked():
                yield

        with patch.object(service, "locked_pool", side_effect=flip_before_reconcile):
            res = service.refresh_quotas(entry_id=first, force=False)
        self.assertTrue(res["ok"])
        self.assertEqual(load_pool("openai-codex").entries()[0].last_error_reason, "proactive_window_pause")

        with patch.object(service, "load_config", side_effect=OSError("locked")):
            self.assertEqual(service.get_pool_overview()["accounts"][0]["status"], "quota_reserved")
            self.assertEqual(load_pool("openai-codex").entries()[0].last_error_reason, "proactive_window_pause")

        self.assertTrue(service.update_plugin_settings({"reserve_5h_enabled": False, "reserve_7d_enabled": True, "reserve_7d_pct": 20})["ok"])
        self._refresh(first, self._usage(100, seconds=600, weekly=80, week_seconds=50000, banked=1))
        self._refresh(second, self._usage(100, seconds=600, weekly=10, week_seconds=50000))
        mixed = service.get_pool_overview()
        acc1 = mixed["accounts"][0]
        self.assertEqual((acc1["status"], acc1["status_detail"]), ("quota_reserved", "7d"))
        self.assertTrue(acc1["quota"]["quota_exhausted"])
        self.assertEqual(mixed["reset_target"], first)

        self.assertTrue(service.update_plugin_settings({"reserve_5h_enabled": False, "reserve_7d_enabled": False})["ok"])
        self._refresh(first, self._usage(0, seconds=18000, weekly=80, week_seconds=50000))
        with patch.object(ping, "live_models", return_value=["small"]):
            self.assertTrue(ping.configure(first, mode="reset", model="small", consent=True)["ok"])
        self.assertTrue(service.update_plugin_settings({"reserve_7d_enabled": True, "reserve_7d_pct": 20})["ok"])
        now = time.time()
        with patch("time.time", return_value=now):
            sample = self._sample(now, 0, 80, 18000)
            with patch.object(service, "fetch_account_usage", return_value=sample), patch.object(ping, "send_ping") as send:
                ping.tick()
                send.assert_not_called()
        blocked_cfg = service.load_plugin_state()["auto_ping"][first]
        self.assertEqual(blocked_cfg["reason"], "weekly")
        self.assertGreater(blocked_cfg["next"], now + 40000)

        self.assertTrue(service.update_plugin_settings({"reserve_7d_enabled": False})["ok"])
        unblocked_cfg = service.load_plugin_state()["auto_ping"][first]
        self.assertLess(unblocked_cfg["next"], now + 100)

        fresh_now = time.time() + 120
        fresh_quota = {
            "fetched_at": fresh_now - 5, "started_at": fresh_now - 5, "session_applicable": True, "weekly_applicable": True,
            "session_used_pct": 0, "session_reset_at": fresh_now - 5 + 18000,
            "weekly_used_pct": 80, "weekly_reset_at": fresh_now + 50000, "banked_resets": 0,
        }
        state = service.load_plugin_state()
        state["quota_cache"][first] = fresh_quota
        state["auto_ping"][first]["next"] = fresh_now - 1
        state["auto_ping"][first].pop("reason", None)
        service.save_plugin_state(state)
        with patch("time.time", return_value=fresh_now):
            self.assertTrue(service.update_plugin_settings({"reserve_7d_enabled": True, "reserve_7d_pct": 20})["ok"])
            entry1 = load_pool("openai-codex").entries()[0]
            with patch.object(ping, "send_ping") as send:
                ping._dispatch(first, state["auto_ping"][first]["revision"], entry1.runtime_api_key, "small", entry1.request_count, fresh_quota, lambda: True)
                send.assert_not_called()
            after_dispatch = service.load_plugin_state()["auto_ping"][first]
        self.assertEqual(after_dispatch["reason"], "weekly")
        self.assertGreater(after_dispatch["next"], fresh_now + 40000)

    def _drain_refresh_workers(self) -> None:
        while True:
            active = [t for t in threading.enumerate() if t.name == "codex-quota-refresh" and t.is_alive()]
            if not active:
                break
            for worker in active:
                worker.join(8)
                self.assertFalse(worker.is_alive())

    def test_active_traffic_reserve_ttls_and_retry_backoff(self) -> None:
        base = 1_700_000_000.0
        reserve = {"session": 10, "weekly": None}
        far = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 74, "session_reset_at": base + 3600, "session_applicable": True},
            base + 120, ttl_seconds=600, reserve=reserve,
        )
        self.assertFalse(far["is_stale"])
        self.assertEqual(far["next_check_at"], base + 600)
        near_before = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 75, "session_reset_at": base + 3600, "session_applicable": True},
            base + 59, ttl_seconds=600, reserve=reserve,
        )
        self.assertFalse(near_before["is_stale"])
        near_due = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 75, "session_reset_at": base + 3600, "session_applicable": True},
            base + 61, ttl_seconds=600, reserve=reserve,
        )
        self.assertTrue(near_due["is_stale"])
        self.assertEqual(near_due["next_check_at"], base + 60)
        paused = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 90, "session_reset_at": base + 3600, "session_applicable": True},
            base + 120, ttl_seconds=600, reserve=reserve,
        )
        self.assertTrue(paused["quota_reserved"])
        self.assertFalse(paused["is_stale"])
        self.assertEqual(paused["next_check_at"], base + 600)

        far_active_before = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 74, "session_reset_at": base + 3600, "session_applicable": True},
            base + 59, ttl_seconds=600, reserve=reserve, active_traffic=True,
        )
        self.assertFalse(far_active_before["is_stale"])
        self.assertEqual(far_active_before["next_check_at"], base + 60)
        far_active_due = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 74, "session_reset_at": base + 3600, "session_applicable": True},
            base + 61, ttl_seconds=600, reserve=reserve, active_traffic=True,
        )
        self.assertTrue(far_active_due["is_stale"])
        far_active_shorter_ttl = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 74, "session_reset_at": base + 3600, "session_applicable": True},
            base + 45, ttl_seconds=45, reserve=reserve, active_traffic=True,
        )
        self.assertTrue(far_active_shorter_ttl["is_stale"])
        self.assertEqual(far_active_shorter_ttl["next_check_at"], base + 45)
        near_active_before = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 75, "session_reset_at": base + 3600, "session_applicable": True},
            base + 29, ttl_seconds=600, reserve=reserve, active_traffic=True,
        )
        self.assertFalse(near_active_before["is_stale"])
        self.assertEqual(near_active_before["next_check_at"], base + 30)
        near_active_due = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 75, "session_reset_at": base + 3600, "session_applicable": True},
            base + 31, ttl_seconds=600, reserve=reserve, active_traffic=True,
        )
        self.assertTrue(near_active_due["is_stale"])
        no_reserve_active = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 75, "session_reset_at": base + 3600, "session_applicable": True},
            base + 120, ttl_seconds=600, reserve={"session": None, "weekly": None}, active_traffic=True,
        )
        self.assertFalse(no_reserve_active["is_stale"])
        self.assertEqual(no_reserve_active["next_check_at"], base + 600)
        paused_active = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 90, "session_reset_at": base + 3600, "session_applicable": True},
            base + 120, ttl_seconds=600, reserve=reserve, active_traffic=True,
        )
        self.assertTrue(paused_active["quota_reserved"])
        self.assertFalse(paused_active["is_stale"])
        self.assertEqual(paused_active["next_check_at"], base + 600)
        exhausted_active = availability.inspect_quota(
            {"fetched_at": base, "session_used_pct": 100, "session_reset_at": base + 3600, "session_applicable": True},
            base + 120, ttl_seconds=600, reserve=reserve, active_traffic=True,
        )
        self.assertTrue(exhausted_active["quota_exhausted"])
        self.assertFalse(exhausted_active["is_stale"])
        self.assertEqual(exhausted_active["next_check_at"], base + 600)
        failed_backoff = availability.inspect_quota(
            {
                "fetched_at": base, "session_used_pct": 75, "session_reset_at": base + 3600,
                "session_applicable": True, "last_error": "Usage snapshot unavailable", "last_attempt_at": base + 10,
            },
            base + 40, ttl_seconds=600, reserve=reserve, active_traffic=True,
        )
        self.assertFalse(failed_backoff["is_stale"])
        self.assertEqual(failed_backoff["next_check_at"], base + 70)
        failed_due = availability.inspect_quota(
            {
                "fetched_at": base, "session_used_pct": 75, "session_reset_at": base + 3600,
                "session_applicable": True, "last_error": "Usage snapshot unavailable", "last_attempt_at": base + 10,
            },
            base + 70, ttl_seconds=600, reserve=reserve, active_traffic=True,
        )
        self.assertTrue(failed_due["is_stale"])

    def test_hooks_and_virtual_seat_refresh_targeting(self) -> None:
        with patch.object(plugin_entry, "_schedule_refresh") as sched:
            plugin_entry._after_api_request(provider="anthropic")
            sched.assert_not_called()
            plugin_entry._after_api_request(provider="openai-codex")
            plugin_entry._after_api_request(provider="codex-alice")
            self.assertEqual(
                sched.call_args_list,
                [call(from_api_call=True, provider="openai-codex"), call(from_api_call=True, provider="codex-alice")],
            )

        ctx = MagicMock()
        ctx.plugin_id = "hermes_validate_probe_plugin"
        plugin_entry.register(ctx)
        registered_hooks = [c.args[0] for c in ctx.register_hook.call_args_list]
        self.assertIn("post_api_request", registered_hooks)

        first, second = self._seed_primary_and_secondary()
        self.assertTrue(service.update_plugin_settings({"reserve_5h_enabled": True, "reserve_5h_pct": 10, "quota_refresh_minutes": 5})["ok"])
        t0 = time.time() - 500
        with patch("time.time", return_value=t0), patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(t0, used=20, weekly=10)) as usage:
            seeded = service.refresh_quotas(force=True)
            self.assertTrue(seeded["ok"])
            self.assertEqual(usage.call_count, 2)
        t1 = t0 + 65
        with patch("time.time", return_value=t1), patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(t1, used=21, weekly=10)) as usage:
            idle = service.refresh_quotas()
            self.assertTrue(idle["ok"])
            self.assertEqual((idle["data"]["updated"], idle["data"]["skipped"]), (0, 2))
            usage.assert_not_called()
        with patch("time.time", return_value=t1), patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(t1, used=22, weekly=10)) as usage:
            alice_only = service.refresh_quotas(active_traffic=True, provider="codex-alice")
            self.assertTrue(alice_only["ok"])
            self.assertEqual(alice_only["data"]["updated_ids"], [first])
            self.assertEqual(alice_only["data"]["skipped"], 0)
            usage.assert_called_once()
        with patch("time.time", return_value=t1), patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(t1, used=23, weekly=10)) as usage:
            fallback = service.refresh_quotas(active_traffic=True, provider="codex-missing")
            self.assertTrue(fallback["ok"])
            self.assertNotEqual(fallback.get("error"), "account_not_found")
            self.assertEqual(fallback["data"]["updated_ids"], [second])
            self.assertEqual(fallback["data"]["skipped"], 1)
            usage.assert_called_once()

        state = service.load_plugin_state()
        state["seat_slugs"]["deleted-ghost-id"] = "codex-retired"
        service.save_plugin_state(state)
        t2 = t1 + 65
        with patch("time.time", return_value=t2), patch.object(service, "fetch_account_usage", side_effect=lambda *a, **kw: self._sample(t2, used=24, weekly=10)) as usage:
            stale = service.refresh_quotas(active_traffic=True, provider="codex-retired")
            self.assertTrue(stale["ok"])
            self.assertNotIn("error", stale)
            self.assertEqual(set(stale["data"]["updated_ids"]), {first, second})
            self.assertEqual(usage.call_count, 2)

        entered, release = threading.Event(), threading.Event()
        queued_calls = []

        def fake_refresh(*, entry_id=None, force=False, active_traffic=False, provider=None):
            queued_calls.append((active_traffic, provider))
            if provider == "codex-alice":
                entered.set()
                if not release.wait(8):
                    raise TimeoutError
            return {"ok": True, "data": {"updated": 0, "benches_changed": False, "errors": {}}}

        with patch.object(plugin_entry, "refresh_quotas", side_effect=fake_refresh):
            plugin_entry._after_api_request(provider="codex-alice")
            try:
                self.assertTrue(entered.wait(8))
                plugin_entry._after_api_request(provider="codex-bob")
                plugin_entry._after_api_request(provider="codex-bob")
            finally:
                release.set()
                self._drain_refresh_workers()
        self.assertEqual(queued_calls, [(True, "codex-alice"), (True, "codex-bob")])

    def _load_plugin_instance(self):
        spec = importlib.util.spec_from_file_location(
            "codex_multi_account_pkg",
            REPO_ROOT / "__init__.py",
            submodule_search_locations=[str(REPO_ROOT)],
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_seat_active_traffic_refresh_survives_turn_and_open_merges(self) -> None:
        first, second = self._seed_primary_and_secondary()

        def _run_busy_seat(with_open: bool) -> None:
            self.assertTrue(service.update_plugin_settings({"auto_promote_least_used": True})["ok"])
            self.assertTrue(service.set_pool_strategy("least_used")["ok"])
            entered, release = threading.Event(), threading.Event()
            calls = []

            def record_refresh(**kwargs):
                calls.append(dict(kwargs))
                if kwargs.get("provider") == "codex-a":
                    entered.set()
                    if not release.wait(8):
                        raise TimeoutError
                return {"ok": True, "data": {"updated": 0, "benches_changed": False, "errors": {}}}

            with (
                patch.object(plugin_entry, "refresh_quotas", side_effect=record_refresh),
                patch.object(plugin_entry, "balance_least_used") as balance_spy,
            ):
                plugin_entry._after_api_request(provider="codex-a")
                try:
                    self.assertTrue(entered.wait(8))
                    plugin_entry._after_turn()
                    if with_open:
                        plugin_entry._on_session_open()
                    plugin_entry._after_api_request(provider="codex-b")
                finally:
                    release.set()
                    self._drain_refresh_workers()
            self.assertEqual(calls, [{"active_traffic": True, "provider": "codex-a"}, {}, {"active_traffic": True, "provider": "codex-b"}])
            if with_open:
                balance_spy.assert_called_once()
            else:
                balance_spy.assert_not_called()

        for with_open in (False, True):
            with self.subTest(with_open=with_open):
                _run_busy_seat(with_open)

        self.assertTrue(service.update_plugin_settings({"reserve_5h_enabled": True, "reserve_5h_pct": 10, "quota_refresh_minutes": 5})["ok"])
        now = time.time()
        entries_map = {e.id: e.access_token for e in load_pool("openai-codex").entries()}
        state = service.load_plugin_state()
        state["quota_cache"][first] = {
            "fetched_at": now - 65, "session_used_pct": 20, "session_reset_at": now + 3600, "session_applicable": True,
        }
        state["quota_cache"][second] = {
            "fetched_at": now - 35, "session_used_pct": 75, "session_reset_at": now + 3600, "session_applicable": True,
        }
        service.save_plugin_state(state)

        entered_ttl, release_ttl = threading.Event(), threading.Event()
        fetched_tokens: list[str | None] = []

        def ttl_usage(provider, *, api_key=None, **kwargs):
            fetched_tokens.append(api_key)
            if api_key == entries_map[first] and not entered_ttl.is_set():
                entered_ttl.set()
                if not release_ttl.wait(8):
                    raise TimeoutError
                return self._sample(now, used=20, weekly=10)
            return self._sample(now, used=76, weekly=10)

        with (
            patch("time.time", return_value=now),
            patch.object(service, "fetch_account_usage", side_effect=ttl_usage),
        ):
            plugin_entry._after_api_request(provider="codex-alice")
            try:
                self.assertTrue(entered_ttl.wait(8))
                plugin_entry._after_turn()
                plugin_entry._on_session_open()
                plugin_entry._after_api_request(provider="codex-bob")
            finally:
                release_ttl.set()
                self._drain_refresh_workers()
        self.assertEqual(fetched_tokens, [entries_map[first], entries_map[second]])

        entered_merge, release_merge = threading.Event(), threading.Event()
        merged_calls = []

        def merge_refresh(**kwargs):
            merged_calls.append(dict(kwargs))
            if kwargs.get("provider") == "codex-a":
                entered_merge.set()
                if not release_merge.wait(8):
                    raise TimeoutError
            return {"ok": True, "data": {"updated": 0, "benches_changed": False, "errors": {}}}

        with (
            patch.object(plugin_entry, "refresh_quotas", side_effect=merge_refresh),
            patch.object(plugin_entry, "get_pool_overview") as overview_spy,
        ):
            plugin_entry._after_api_request(provider="codex-a")
            try:
                self.assertTrue(entered_merge.wait(8))
                plugin_entry._after_turn()
                plugin_entry._after_api_request(provider="openai-codex")
            finally:
                release_merge.set()
                self._drain_refresh_workers()
        self.assertEqual(merged_calls, [{"active_traffic": True, "provider": "codex-a"}, {"active_traffic": True, "provider": None}])
        overview_spy.assert_called_once()

    def test_429_reset_defers_until_full_pool_refresh_completes(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self.assertTrue(service.activate_chat_model(model="gpt-6-sol")["ok"])
        self.assertTrue(service.update_plugin_settings({"auto_redeem_reset": True})["ok"])
        self._refresh(first, self._usage(100, seconds=5400, banked=1))
        self._refresh(second, self._usage(20, seconds=5400))
        state = service.load_plugin_state()
        for aid in (first, second):
            state["quota_cache"][aid]["fetched_at"] -= 600
        service.save_plugin_state(state)

        entries = {e.id: e.access_token for e in load_pool("openai-codex").entries()}
        entered_429, release_429 = threading.Event(), threading.Event()
        events = []
        real_refresh = service.refresh_quotas
        real_redeem = service.maybe_redeem_reset

        def spy_refresh(**kwargs):
            events.append(("refresh", kwargs.get("provider")))
            return real_refresh(**kwargs)

        def spy_redeem(model=None):
            events.append(("redeem_check", model))
            return real_redeem(model)

        def fake_usage(provider, *, api_key=None, **kwargs):
            if api_key == entries[first]:
                if not entered_429.is_set():
                    entered_429.set()
                    if not release_429.wait(8):
                        raise TimeoutError
                return self._usage(100, seconds=5400, banked=1)
            return self._usage(100, seconds=5400)

        receipt = CodexResetRedeemResult(status="reset", message="Done", available_count=0, windows_reset=1)
        with (
            patch.object(plugin_entry, "refresh_quotas", side_effect=spy_refresh),
            patch.object(plugin_entry, "maybe_redeem_reset", side_effect=spy_redeem),
            patch.object(service, "fetch_account_usage", side_effect=fake_usage),
            patch.object(service, "redeem_codex_reset_credit", return_value=receipt) as redeem,
        ):
            plugin_entry._after_api_request(provider="codex-alice")
            try:
                self.assertTrue(entered_429.wait(8))
                plugin_entry._on_request_error(
                    provider="openai-codex", status_code=429, model="gpt-6-sol", session_id="s1", api_request_id="r1",
                )
                plugin_entry._on_request_error(
                    provider="openai-codex", status_code=429, model="gpt-6-other", session_id="s1", api_request_id="r2",
                )
            finally:
                release_429.set()
                self._drain_refresh_workers()
        self.assertEqual(
            events,
            [("refresh", "codex-alice"), ("refresh", None), ("redeem_check", "gpt-6-sol"), ("redeem_check", "gpt-6-other")],
        )
        redeem.assert_called_once()

        direct_events = []
        with (
            patch.object(plugin_entry, "refresh_quotas", side_effect=lambda **kw: (direct_events.append(("refresh", kw.get("provider"))), {"ok": True, "data": {"updated": 0}})[1]),
            patch.object(plugin_entry, "maybe_redeem_reset", side_effect=lambda m=None: direct_events.append(("redeem_check", m))),
        ):
            plugin_entry._schedule_refresh(from_api_call=True, provider="codex-alice", limited_model="gpt-6-sol")
            self._drain_refresh_workers()
        self.assertEqual(direct_events, [("refresh", "codex-alice"), ("refresh", None), ("redeem_check", "gpt-6-sol")])

    def test_multi_profile_refresh_owners_isolate_queues_across_load_and_unload(self) -> None:
        shared = service.SHARED_RUNTIME
        home_a = self.hermes_home
        home_b = self.case_dir / "profile_b"
        home_b.mkdir(parents=True, exist_ok=True)
        mod_a = self._load_plugin_instance()
        mod_b = self._load_plugin_instance()
        entered_a, release_a, b_done = threading.Event(), threading.Event(), threading.Event()
        calls_a, calls_b = [], []
        b_threads: list[threading.Thread] = []
        try:
            ctx_a = MagicMock(plugin_id="hermes_validate_probe_plugin")
            ctx_b = MagicMock(plugin_id="hermes_validate_probe_plugin")
            mod_a.register(ctx_a)
            self.assertEqual(mod_a.owned_homes, {home_a})
            self.assertIs(shared.refresh_owners[home_a], mod_a._MODULE_TOKEN)

            def refresh_a(**kwargs):
                calls_a.append(dict(kwargs))
                if kwargs.get("provider") == "codex-a":
                    entered_a.set()
                    if not release_a.wait(8):
                        raise TimeoutError
                return {"ok": True, "data": {"updated": 0, "benches_changed": False, "errors": {}}}

            def refresh_b(**kwargs):
                calls_b.append(dict(kwargs))
                b_threads.append(threading.current_thread())
                b_done.set()
                return {"ok": True, "data": {"updated": 0, "benches_changed": False, "errors": {}}}

            with (
                patch.object(mod_a, "refresh_quotas", side_effect=refresh_a),
                patch.object(mod_b, "refresh_quotas", side_effect=refresh_b),
            ):
                mod_a._after_api_request(provider="codex-a")
                try:
                    self.assertTrue(entered_a.wait(8))
                    mod_a._after_api_request(provider="codex-q")
                    with patch.dict(os.environ, {"HERMES_HOME": str(home_b)}):
                        mod_b.register(ctx_b)
                        self.assertEqual(mod_b.owned_homes, {home_b})
                        self.assertIs(shared.refresh_owners[home_a], mod_a._MODULE_TOKEN)
                        self.assertIs(shared.refresh_owners[home_b], mod_b._MODULE_TOKEN)
                        mod_b._after_api_request(provider="codex-b")
                        self.assertTrue(b_done.wait(8))
                        b_threads[0].join(8)
                        self.assertFalse(b_threads[0].is_alive())
                        mod_b._on_plugin_unload()
                    self.assertEqual(mod_b.owned_homes, set())
                    self.assertNotIn(home_b, shared.refresh_owners)
                    self.assertIs(shared.refresh_owners[home_a], mod_a._MODULE_TOKEN)
                    self.assertIs(shared.refresh_dispatches[home_a], mod_a._schedule_refresh)
                    self.assertEqual(shared.pending_refreshes[home_a]["api_providers"], ["codex-q"])
                finally:
                    release_a.set()
                    self._drain_refresh_workers()

            self.assertEqual(calls_a, [{"active_traffic": True, "provider": "codex-a"}, {"active_traffic": True, "provider": "codex-q"}])
            self.assertEqual(calls_b, [{"active_traffic": True, "provider": "codex-b"}])
            self.assertNotIn(home_a, shared.pending_refreshes)
        finally:
            mod_a._on_plugin_unload()
            mod_b._on_plugin_unload()
            self._drain_refresh_workers()
            for target_home in (home_a, home_b):
                shared.pending_refreshes.pop(target_home, None)
                shared.workers.discard(target_home)
                shared.worker_owners.pop(target_home, None)
                shared.refresh_owners.pop(target_home, None)
                shared.refresh_dispatches.pop(target_home, None)
                shared.legacy_waiters.discard(target_home)

    def test_reload_handoff_preserves_queue_without_pop_drop_and_drains_legacy_worker(self) -> None:
        shared = service.SHARED_RUNTIME
        old_mod = self._load_plugin_instance()
        new_mod = self._load_plugin_instance()
        third_mod = self._load_plugin_instance()
        old_calls, new_calls, third_calls = [], [], []
        old_entered, old_release = threading.Event(), threading.Event()
        try:
            old_mod.register(MagicMock(plugin_id="hermes_validate_probe_plugin"))

            def old_refresh(**kwargs):
                old_calls.append(dict(kwargs))
                old_entered.set()
                if not old_release.wait(8):
                    raise TimeoutError
                return {"ok": True, "data": {"updated": 0, "benches_changed": False, "errors": {}}}

            def new_refresh(**kwargs):
                new_calls.append(dict(kwargs))
                return {"ok": True, "data": {"updated": 0, "benches_changed": False, "errors": {}}}

            with (
                patch.object(old_mod, "refresh_quotas", side_effect=old_refresh),
                patch.object(new_mod, "refresh_quotas", side_effect=new_refresh),
            ):
                old_mod._after_api_request(provider="codex-a")
                try:
                    self.assertTrue(old_entered.wait(8))
                    old_mod._on_plugin_unload()
                    new_mod.register(MagicMock(plugin_id="hermes_validate_probe_plugin"))
                    self.assertIs(shared.refresh_owners[self.hermes_home], new_mod._MODULE_TOKEN)
                    new_mod._after_api_request(provider="codex-b")
                    new_mod._after_api_request(provider="codex-c")
                    self.assertEqual(shared.pending_refreshes[self.hermes_home]["api_providers"], ["codex-b", "codex-c"])
                finally:
                    old_release.set()
                    self._drain_refresh_workers()

            self.assertEqual(old_calls, [{"active_traffic": True, "provider": "codex-a"}])
            self.assertEqual(new_calls, [{"active_traffic": True, "provider": "codex-b"}, {"active_traffic": True, "provider": "codex-c"}])
            self.assertNotIn(self.hermes_home, shared.workers)
            self.assertNotIn(self.hermes_home, shared.worker_owners)
            self.assertNotIn(self.hermes_home, shared.pending_refreshes)

            third_mod.register(MagicMock(plugin_id="hermes_validate_probe_plugin"))
            shared.pending_refreshes[self.hermes_home] = {
                "opening": False, "full_pool": False, "limited_models": [], "api_providers": ["codex-forwarded"],
                "owner": new_mod._MODULE_TOKEN, "dispatch": new_mod._schedule_refresh,
            }
            with patch.object(third_mod, "refresh_quotas", side_effect=lambda **kw: (third_calls.append(dict(kw)), {"ok": True, "data": {"updated": 0}})[1]):
                new_mod._schedule_refresh(_drain_only=True)
                self._drain_refresh_workers()
            self.assertEqual(third_calls, [{"active_traffic": True, "provider": "codex-forwarded"}])

            fourth_mod = self._load_plugin_instance()
            fifth_mod = self._load_plugin_instance()
            try:
                shared.pending_refreshes[self.hermes_home] = {
                    "opening": False, "full_pool": False, "limited_models": ["gpt-6-sol"], "api_providers": [],
                    "owner": third_mod._MODULE_TOKEN, "dispatch": third_mod._schedule_refresh,
                }
                third_mod._on_plugin_unload()
                self.assertEqual(shared.pending_refreshes[self.hermes_home]["limited_models"], ["gpt-6-sol"])
                fourth_calls = []
                with patch.object(fourth_mod, "refresh_quotas", side_effect=lambda **kw: (fourth_calls.append(dict(kw)), {"ok": True, "data": {"updated": 0}})[1]):
                    fourth_mod.register(MagicMock(plugin_id="hermes_validate_probe_plugin"))
                    self._drain_refresh_workers()
                self.assertEqual(fourth_calls, [{}])
                self.assertNotIn(self.hermes_home, shared.pending_refreshes)

                gap_entered, gap_release = threading.Event(), threading.Event()
                gap_calls_old, gap_calls_new = [], []
                with patch.object(
                    fourth_mod,
                    "refresh_quotas",
                    side_effect=lambda **kw: (gap_calls_old.append(dict(kw)), gap_entered.set(), gap_release.wait(8), {"ok": True, "data": {"updated": 0}})[3],
                ):
                    fourth_mod._after_api_request(provider="codex-gap-a")
                    self.assertTrue(gap_entered.wait(8))
                    fourth_mod._after_api_request(provider="codex-gap-b")
                    fourth_mod._on_plugin_unload()
                    gap_release.set()
                    self._drain_refresh_workers()
                self.assertEqual(gap_calls_old, [{"active_traffic": True, "provider": "codex-gap-a"}])
                self.assertEqual(shared.pending_refreshes[self.hermes_home]["api_providers"], ["codex-gap-b"])
                with patch.object(fifth_mod, "refresh_quotas", side_effect=lambda **kw: (gap_calls_new.append(dict(kw)), {"ok": True, "data": {"updated": 0}})[1]):
                    fifth_mod.register(MagicMock(plugin_id="hermes_validate_probe_plugin"))
                    self._drain_refresh_workers()
                self.assertEqual(gap_calls_new, [{"active_traffic": True, "provider": "codex-gap-b"}])
                self.assertNotIn(self.hermes_home, shared.pending_refreshes)
            finally:
                fourth_mod._on_plugin_unload()
                fifth_mod._on_plugin_unload()

            third_mod.register(MagicMock(plugin_id="hermes_validate_probe_plugin"))
            legacy_calls = []
            shared.workers.add(self.hermes_home)
            shared.worker_owners.pop(self.hermes_home, None)
            with patch.object(third_mod, "refresh_quotas", side_effect=lambda **kw: (legacy_calls.append(dict(kw)), {"ok": True, "data": {"updated": 0}})[1]):
                third_mod._after_api_request(provider="codex-legacy")
                third_mod._after_turn()
                third_mod._after_turn()
                self.assertIn(self.hermes_home, shared.legacy_waiters)
                self.assertEqual(shared.pending_refreshes[self.hermes_home]["api_providers"], ["codex-legacy"])
                self.assertTrue(shared.pending_refreshes[self.hermes_home]["full_pool"])
                shared.workers.discard(self.hermes_home)
                self._drain_refresh_workers()
            self.assertEqual(legacy_calls, [{}, {"active_traffic": True, "provider": "codex-legacy"}])
            self.assertNotIn(self.hermes_home, shared.legacy_waiters)
            self.assertNotIn(self.hermes_home, shared.pending_refreshes)
        finally:
            old_mod._on_plugin_unload()
            new_mod._on_plugin_unload()
            third_mod._on_plugin_unload()
            self._drain_refresh_workers()
            shared.pending_refreshes.pop(self.hermes_home, None)
            shared.workers.discard(self.hermes_home)
            shared.worker_owners.pop(self.hermes_home, None)
            shared.refresh_owners.pop(self.hermes_home, None)
            shared.refresh_dispatches.pop(self.hermes_home, None)
            shared.legacy_waiters.discard(self.hermes_home)

    def test_refresh_worker_preserves_remaining_work_on_balance_redeem_and_spawn_faults(self) -> None:
        shared = service.SHARED_RUNTIME
        self.assertTrue(service.update_plugin_settings({"auto_promote_least_used": True, "auto_redeem_reset": True})["ok"])
        self.assertTrue(service.set_pool_strategy("least_used")["ok"])

        redeem_calls = []

        def redeem_second_too(model_name):
            redeem_calls.append(model_name)
            if model_name == "gpt-6-sol":
                raise RuntimeError("redeem failed")

        with (
            patch.object(plugin_entry, "refresh_quotas", return_value={"ok": True, "data": {"updated": 0}}),
            patch.object(plugin_entry, "balance_least_used", side_effect=RuntimeError("balance boom")),
            patch.object(plugin_entry, "maybe_redeem_reset", side_effect=redeem_second_too),
            patch.object(plugin_entry, "get_pool_overview") as overview_spy,
        ):
            plugin_entry._schedule_refresh(opening=True, limited_models=["gpt-6-sol", "gpt-6-other"])
            self._drain_refresh_workers()
        self.assertEqual(redeem_calls, ["gpt-6-sol", "gpt-6-other"])
        overview_spy.assert_called_once()

        mod_unload = self._load_plugin_instance()
        mod_fail = self._load_plugin_instance()
        try:
            mod_unload.register(MagicMock(plugin_id="hermes_validate_probe_plugin"))
            with (
                patch.object(mod_unload, "refresh_quotas", return_value={"ok": True, "data": {"updated": 0}}),
                patch.object(mod_unload, "maybe_redeem_reset", side_effect=lambda _m: mod_unload._unloaded.set()),
            ):
                mod_unload._schedule_refresh(limited_models=["gpt-6-sol", "gpt-6-other"])
                self._drain_refresh_workers()
            self.assertEqual(shared.pending_refreshes[self.hermes_home]["limited_models"], ["gpt-6-other"])

            shared.pending_refreshes.pop(self.hermes_home, None)
            mod_fail.register(MagicMock(plugin_id="hermes_validate_probe_plugin"))
            with patch.object(mod_fail, "refresh_quotas", side_effect=RuntimeError("refresh boom")):
                mod_fail._schedule_refresh(limited_model="gpt-6-sol")
                self._drain_refresh_workers()
            self.assertEqual(shared.pending_refreshes[self.hermes_home]["limited_models"], ["gpt-6-sol"])

            shared.pending_refreshes[self.hermes_home] = {
                "opening": False, "full_pool": False, "limited_models": ["gpt-6-keep"], "api_providers": ["codex-keep"],
                "owner": mod_fail._MODULE_TOKEN, "dispatch": mod_fail._schedule_refresh,
            }
            with patch.object(threading.Thread, "start", side_effect=RuntimeError("thread cap")):
                with self.assertRaises(RuntimeError):
                    mod_fail._schedule_refresh(from_api_call=True, provider="codex-y")
                with self.assertRaises(RuntimeError):
                    mod_fail._schedule_refresh(opening=True, limited_model="gpt-6-new")
            self.assertNotIn(self.hermes_home, shared.workers)
            self.assertNotIn(self.hermes_home, shared.worker_owners)
            kept = shared.pending_refreshes[self.hermes_home]
            self.assertTrue(kept["opening"])
            self.assertEqual(kept["limited_models"], ["gpt-6-keep", "gpt-6-new"])
            self.assertEqual(kept["api_providers"], ["codex-keep", "codex-y"])
        finally:
            mod_unload._on_plugin_unload()
            mod_fail._on_plugin_unload()
            self._drain_refresh_workers()
            shared.pending_refreshes.pop(self.hermes_home, None)
            shared.workers.discard(self.hermes_home)
            shared.worker_owners.pop(self.hermes_home, None)
            shared.refresh_owners.pop(self.hermes_home, None)
            shared.refresh_dispatches.pop(self.hermes_home, None)

    def test_two_profiles_keep_same_seat_slug_listed_and_isolated_on_disable_or_unload(self) -> None:
        home_a = self.hermes_home
        home_b = self.case_dir / "profile_b"
        home_b.mkdir(parents=True, exist_ok=True)
        id_a, _ = self._seed_primary_and_secondary()
        tok_a = next(e.access_token for e in load_pool("openai-codex").entries() if e.id == id_a)
        virtual_providers.sync_virtual_providers()

        with patch.dict(os.environ, {"HERMES_HOME": str(home_b)}):
            tok_b = _make_fake_jwt(email="alice-work@example.com", account_id="cccc3333-3333", sub="user-work", plan="pro")
            res_b = oauth_flow.commit_oauth_tokens(access_token=tok_b, refresh_token="rt-b", explicit_label="alice", source_flow="device_code")
            self.assertTrue(res_b["ok"])
            id_b = res_b["data"]["id"]
            self.assertEqual(virtual_providers.sync_virtual_providers(), ["codex-alice"])
            self.assertTrue(service.rename_account(id_b, "AliceWork")["ok"])
            seats_b = virtual_providers.sync_virtual_providers()
            self.assertEqual(seats_b, ["codex-alice"])

            prof_b = get_provider_profile("codex-alice")
            self.assertTrue(prof_b.listed())
            self.assertEqual(prof_b.entry_id, id_b)
            self.assertIn("AliceWork", prof_b.display_name)
            self.assertEqual(prof_b.resolve_api_key_secret()[0], tok_b)
            self.assertGreater(len(prof_b.picker_catalog(False)), 0)

        try:
            prof_a = get_provider_profile("codex-alice")
            self.assertTrue(prof_a.listed())
            self.assertEqual(prof_a.entry_id, id_a)
            self.assertIn("alice", prof_a.display_name)
            self.assertEqual(prof_a.resolve_api_key_secret()[0], tok_a)
            self.assertGreater(len(prof_a.picker_catalog(False)), 0)

            with patch.dict(os.environ, {"HERMES_HOME": str(home_b)}):
                virtual_providers.deactivate_virtual_providers_in_memory()
                disabled_b = get_provider_profile("codex-alice")
                self.assertFalse(disabled_b.listed())
                self.assertIsNone(disabled_b.resolve_api_key_secret())
                self.assertEqual(disabled_b.picker_catalog(False), [])
            self.assertTrue(get_provider_profile("codex-alice").listed())
            self.assertEqual(get_provider_profile("codex-alice").resolve_api_key_secret()[0], tok_a)

            with patch.dict(os.environ, {"HERMES_HOME": str(home_b)}):
                virtual_providers.sync_virtual_providers()
                self.assertTrue(get_provider_profile("codex-alice").listed())
                virtual_providers._disable_seat_profile("codex-alice")
                self.assertFalse(get_provider_profile("codex-alice").listed())
            self.assertTrue(get_provider_profile("codex-alice").listed())
            self.assertEqual(get_provider_profile("codex-alice").resolve_api_key_secret()[0], tok_a)

            standalone = virtual_providers.CodexSeatProfile(
                name="codex-solo", entry_id="solo-1", display_name="Solo",
                static_models=("gpt-6-sol",), fallback_models=("gpt-6-sol",),
            )
            self.assertTrue(standalone.listed())
            self.assertEqual((standalone.entry_id, standalone.display_name, standalone.profile_home), ("solo-1", "Solo", home_a))
        finally:
            with patch.dict(os.environ, {"HERMES_HOME": str(home_b)}):
                virtual_providers.deactivate_virtual_providers_in_memory()
            service.SHARED_RUNTIME.seat_bindings.clear()

    def test_hermes_plugin_validator_passes_with_zero_errors_and_zero_warnings(self) -> None:
        from hermes_cli.plugin_validate import validate_plugin_dir
        from pm.plugin_declarations import read_python_declaration

        report = validate_plugin_dir(REPO_ROOT)
        self.assertEqual(report.failures, [], f"Validator failures: {report.failures}")
        self.assertEqual(report.warnings, [], f"Validator warnings: {report.warnings}")
        self.assertGreaterEqual(len(report.checks), 16)

        decl = read_python_declaration(REPO_ROOT)
        self.assertFalse(decl.installs_packages)

    def test_legacy_runtime_cooldown_marker_stays_exhausted_with_provenance(self) -> None:
        first, _ = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(0, weekly=0))
        now = time.time()
        until = now + 94 * 3600
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted",
            "last_status_at": now - 60,
            "last_error_code": 503,
            "last_error_reason": "runtime_cooldown",
            "last_error_message": "Resuming prior cooldown",
            "last_error_reset_at": until,
            "cooldown_kind": "window",
        })
        rows[0].pop("failure_reason", None)
        persist_pool_entries("openai-codex", rows)

        with patch("time.time", return_value=now):
            overview = service.get_pool_overview(refresh_quota=False)
        acc = overview["accounts"][0]
        self.assertEqual((acc["status"], acc["status_detail"]), ("exhausted", "runtime_cooldown"))
        self.assertEqual(acc["runtime_cooldown_provenance"], "legacy_runtime")
        self.assertAlmostEqual(acc["runtime_cooldown_until"], until, delta=1.0)
        live = load_pool("openai-codex").entries()[0]
        self.assertEqual((live.last_status, live.last_error_code, live.last_error_reason), ("exhausted", 503, "runtime_cooldown"))

    def test_protected_runtime_cooldown_markers_never_autoclear_and_reject_held_clear(self) -> None:
        first, _ = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(0, weekly=0))
        now = time.time()
        cases = [
            ("billing_402_quota_msg", {"last_error_code": 402, "last_error_reason": "billing_limit", "last_error_message": "Billing quota reached", "last_error_reset_at": now + 3600, "cooldown_kind": "window"}, "billing", True),
            ("auth_401_quota_msg", {"last_error_code": 401, "last_error_reason": "unauthorized", "last_error_message": "Quota check failed 401", "last_error_reset_at": now + 1800, "cooldown_kind": "window"}, "auth", True),
            ("auth_403_perm", {"last_error_code": 403, "last_error_reason": "forbidden", "last_error_message": "Rate limit forbidden", "last_error_reset_at": now + 1800, "failure_reason": "auth_permanent"}, "auth", True),
            ("billing_unverified", {"last_error_code": 503, "last_error_reason": "billing_check", "last_error_message": "Billing quota unverified", "last_error_reset_at": now + 900, "failure_reason": "billing_unverified"}, "billing", True),
            ("server_502", {"last_error_code": 502, "last_error_reason": "server_error", "last_error_message": "Upstream bad gateway", "last_error_reset_at": now + 900}, "runtime", False),
        ]
        for label, fields, expected_prov, check_held in cases:
            with self.subTest(case=label):
                rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
                for k in ("failure_reason", "cooldown_kind", "transient_strikes", "transient_at"):
                    rows[0].pop(k, None)
                rows[0].update({"last_status": "exhausted", "last_status_at": now - 5, **fields})
                persist_pool_entries("openai-codex", rows)

                with patch("time.time", return_value=now):
                    overview = service.get_pool_overview(refresh_quota=False)
                acc = overview["accounts"][0]
                self.assertEqual(acc["status"], "exhausted")
                self.assertEqual(acc["runtime_cooldown_provenance"], expected_prov)
                live = load_pool("openai-codex").entries()[0]
                self.assertEqual(live.last_status, "exhausted")

                if check_held:
                    state = service.load_plugin_state()
                    availability._hold_runtime(state, live, fields["last_error_reset_at"])
                    self.assertFalse(availability.clear_held_quota_runtime(state, first))

    def test_reset_runtime_cooldown_clears_only_account_pause_and_preserves_models_priority_and_banked(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(10, weekly=15, banked=3))
        self._refresh(second, self._usage(10, weekly=15))
        now = time.time()
        until = now + 94 * 3600
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted",
            "last_status_at": now - 60,
            "last_error_code": 503,
            "last_error_reason": "runtime_cooldown",
            "last_error_message": "Resuming prior cooldown",
            "last_error_reset_at": until,
            "cooldown_kind": "window",
            "model_cooldowns": {"gpt-6-sol": now + 7200, "gpt-6-luna": now + 5400},
            "model_cooldown_kinds": {"gpt-6-sol": "entitlement", "gpt-6-luna": "window"},
        })
        persist_pool_entries("openai-codex", rows)
        state = service.load_plugin_state()
        availability._hold_runtime(state, load_pool("openai-codex").entries()[0], until)
        service.save_plugin_state(state)

        _, client = self._dashboard_client()
        with client:
            before = client.get("/state").json()
            acc1 = before["accounts"][0]
            self.assertEqual(acc1["runtime_cooldown_provenance"], "legacy_runtime")
            resp = client.post(
                f"/accounts/{first}/reset-runtime",
                json={"expected_until": acc1["runtime_cooldown_until"], "expected_reason": "runtime_cooldown"},
            )
            self.assertEqual(resp.status_code, 200)
            after = resp.json()

        cleared = after["accounts"][0]
        self.assertEqual([a["id"] for a in after["accounts"]], [first, second])
        self.assertEqual(cleared["status"], "ok")
        self.assertIsNone(cleared["runtime_cooldown_until"])
        self.assertIsNone(cleared["runtime_cooldown_provenance"])
        self.assertEqual(cleared["quota"]["banked_resets"], 3)
        self.assertFalse(cleared["quota"]["quota_reserved"])
        self.assertEqual(
            {(m["model"], m["kind"]) for m in cleared["model_cooldowns"]},
            {("gpt-6-sol", "entitlement"), ("gpt-6-luna", "window")},
        )
        live = load_pool("openai-codex").entries()[0]
        self.assertIsNone(live.last_status)
        self.assertEqual(live.model_cooldown_kinds, {"gpt-6-sol": "entitlement", "gpt-6-luna": "window"})
        final_state = service.load_plugin_state()
        self.assertNotIn(first, final_state["runtime_until"])
        self.assertNotIn(first, final_state["runtime_meta"])

    def test_reset_runtime_cooldown_conflicts_and_reapplies_active_quota(self) -> None:
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(100, seconds=600, weekly=10, week_seconds=50000, banked=1))
        self._refresh(second, self._usage(10, seconds=600, weekly=10, week_seconds=50000))
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        now = max(time.time(), float(rows[0].get("last_status_at") or 0), float(rows[0].get("status_cleared_at") or 0)) + 1.0
        until = now + 3600
        rows[0].update({
            "last_status": "exhausted",
            "last_status_at": now,
            "last_error_code": 429,
            "last_error_reason": "rate_limit",
            "last_error_message": "Rate limit reached",
            "last_error_reset_at": until,
            "failure_reason": "rate_limit",
            "model_cooldowns": {"gpt-6-luna": now + 5400},
            "model_cooldown_kinds": {"gpt-6-luna": "window"},
        })
        persist_pool_entries("openai-codex", rows)

        _, client = self._dashboard_client()
        with client, patch("time.time", return_value=now + 1.0):
            acc1 = client.get("/state").json()["accounts"][0]
            self.assertEqual(acc1["status"], "exhausted")
            self.assertEqual(acc1["runtime_cooldown_provenance"], "rate_limit")
            self.assertEqual(client.post(f"/accounts/{first}/reset-runtime", json={"expected_until": until + 30}).status_code, 409)
            mismatch_reason = client.post(f"/accounts/{first}/reset-runtime", json={"expected_reason": "other"})
            self.assertEqual((mismatch_reason.status_code, mismatch_reason.json()["detail"]), (409, "cooldown_changed"))
            self.assertEqual(client.post(f"/accounts/{first}/reset-runtime", json={"unexpected": 1}).status_code, 422)
            self.assertEqual(client.post(f"/accounts/{first}/reset-runtime", json={"expected_until": -5}).status_code, 422)

            reapplied = client.post(
                f"/accounts/{first}/reset-runtime",
                json={"expected_until": acc1["runtime_cooldown_until"], "expected_reason": "rate_limit"},
            )
            self.assertEqual(reapplied.status_code, 200)
            after = reapplied.json()["accounts"][0]
            self.assertEqual(after["status"], "quota_exhausted")
            self.assertTrue(after["quota"]["quota_exhausted"])
            self.assertFalse(after["quota"]["quota_reserved"])
            self.assertEqual([m["model"] for m in after["model_cooldowns"]], ["gpt-6-luna"])

            already_cleared = client.post(
                f"/accounts/{first}/reset-runtime",
                json={"expected_until": acc1["runtime_cooldown_until"], "expected_reason": "rate_limit"},
            )
            self.assertEqual((already_cleared.status_code, already_cleared.json()["detail"]), (409, "cooldown_changed"))

        self.assertFalse(service.reset_runtime_cooldown(first)["ok"])
        self.assertTrue(service.reset_account_cooldown(first, model="gpt-6-luna")["ok"])

    def test_reset_runtime_cooldown_reapplies_active_reserve_pause(self) -> None:
        first, _ = self._seed_primary_and_secondary()
        self.assertTrue(service.update_plugin_settings({"reserve_5h_enabled": True, "reserve_5h_pct": 10})["ok"])
        self._refresh(first, self._usage(92, seconds=600, weekly=10, week_seconds=50000))
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        now = max(time.time(), float(rows[0].get("last_status_at") or 0), float(rows[0].get("status_cleared_at") or 0)) + 1.0
        rows[0].update({
            "last_status": "exhausted",
            "last_status_at": now,
            "last_error_code": 402,
            "last_error_reason": "billing_limit",
            "last_error_message": "Insufficient billing balance",
            "last_error_reset_at": now + 7200,
            "failure_reason": "billing",
        })
        persist_pool_entries("openai-codex", rows)
        state = service.load_plugin_state()
        availability._hold_runtime(state, load_pool("openai-codex").entries()[0], now + 7200)
        service.save_plugin_state(state)

        with patch("time.time", return_value=now + 1.0):
            res = service.reset_runtime_cooldown(first, expected_until=now + 7200, expected_reason="billing_limit")
            self.assertTrue(res["ok"])
            reserved_acc = service.get_pool_overview(refresh_quota=False)["accounts"][0]
        self.assertEqual(reserved_acc["status"], "quota_reserved")
        self.assertTrue(reserved_acc["quota"]["quota_reserved"])
        self.assertNotIn(first, service.load_plugin_state()["runtime_until"])
        self.assertNotIn(first, service.load_plugin_state()["runtime_meta"])

    def test_auto_ping_blocks_cooldown_and_distinguishes_catalog_failures(self) -> None:
        import httpx

        ping = importlib.import_module("codex_multi_account_pkg.codex_pool.auto_ping")
        first, second = self._seed_primary_and_secondary()
        self._refresh(first, self._usage(10, seconds=600, weekly=10, week_seconds=50000))
        self._refresh(second, self._usage(10, seconds=600, weekly=10, week_seconds=50000))
        now = time.time()

        with patch.object(ping, "live_models", return_value=["gpt-6-luna"]):
            self.assertTrue(ping.configure(first, mode="reset", model="gpt-6-luna", consent=True)["ok"])

        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted",
            "last_status_at": now - 5,
            "last_error_code": 503,
            "last_error_reason": "runtime_cooldown",
            "last_error_message": "Resuming prior cooldown",
            "last_error_reset_at": now + 3600,
        })
        persist_pool_entries("openai-codex", rows)
        self.assertEqual(ping.catalog(first), {"ok": False, "error": "cooldown"})
        self.assertEqual(ping.configure(first, mode="reset", model="gpt-6-luna", consent=True), {"ok": False, "error": "cooldown"})
        self.assertTrue(ping.configure(first, mode="off")["ok"])

        self.assertTrue(service.update_plugin_settings({"reserve_5h_enabled": True, "reserve_5h_pct": 10})["ok"])
        self._refresh(first, self._usage(92, seconds=600, weekly=10, week_seconds=50000))
        now2 = time.time() + 5
        rows = [e.to_dict() for e in load_pool("openai-codex").entries()]
        rows[0].update({
            "last_status": "exhausted",
            "last_status_at": now2,
            "last_error_code": 429,
            "last_error_reason": "rate_limit",
            "last_error_message": "Rate limit reached",
            "last_error_reset_at": now2 + 1800,
            "failure_reason": "rate_limit",
        })
        persist_pool_entries("openai-codex", rows)
        with patch("time.time", return_value=now2 + 1):
            reserved_overview = service.get_pool_overview(refresh_quota=False)
            self.assertEqual(reserved_overview["accounts"][0]["status"], "quota_reserved")
            self.assertGreater(service.load_plugin_state()["runtime_until"].get(first, 0), now2 + 1)
            self.assertEqual(ping.catalog(first), {"ok": False, "error": "cooldown"})
            self.assertEqual(ping.configure(first, mode="reset", model="gpt-6-luna", consent=True), {"ok": False, "error": "cooldown"})
            self.assertTrue(ping.configure(first, mode="off")["ok"])

        class _CatalogResp:
            def __init__(self, status_code: int, *, content: bytes = b"{}", body=None, json_err: Exception | None = None):
                self.status_code = status_code
                self.content = content
                self._body = body
                self._json_err = json_err

            def json(self):
                if self._json_err is not None:
                    raise self._json_err
                return self._body

        _, client = self._dashboard_client()
        error_cases = [
            ("http_401", lambda *_a, **_kw: _CatalogResp(401), "catalog_auth"),
            ("http_403", lambda *_a, **_kw: _CatalogResp(403), "catalog_auth"),
            ("http_429", lambda *_a, **_kw: _CatalogResp(429), "catalog_rate_limited"),
            ("http_503", lambda *_a, **_kw: _CatalogResp(503), "catalog_unreachable"),
            ("malformed_json", lambda *_a, **_kw: _CatalogResp(200, content=b"{bad", json_err=ValueError("bad json")), "catalog_unreachable"),
            ("missing_models_list", lambda *_a, **_kw: _CatalogResp(200, body={"unexpected": 1}), "catalog_unreachable"),
            ("httpx_error", MagicMock(side_effect=httpx.ConnectError("down")), "catalog_unreachable"),
            ("os_error", MagicMock(side_effect=OSError("socket closed")), "catalog_unreachable"),
            ("genuine_empty", lambda *_a, **_kw: _CatalogResp(200, body={"models": []}), "catalog"),
        ]
        def _fake_httpx(fake_get):
            class _FakeClient:
                def __init__(self, *args, **kwargs):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

                def get(self, url, headers=None):
                    return fake_get(self, url, headers=headers)

            return SimpleNamespace(Client=_FakeClient, HTTPError=httpx.HTTPError)

        with client:
            for name, fake_get, expected_error in error_cases:
                with self.subTest(case=name), patch.object(virtual_providers, "httpx", _fake_httpx(fake_get)):
                    self.assertEqual(ping.catalog(second), {"ok": False, "error": expected_error})
                    resp = client.get(f"/accounts/{second}/ping-models")
                    self.assertEqual((resp.status_code, resp.json()["detail"]), (400, expected_error))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CodexMultiAccountSuite)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
