"""CLI (`hermes codex-pool`) and chat slash command (`/codex-pool`) handlers."""

from __future__ import annotations

import argparse
from datetime import datetime
import shlex
import webbrowser
from typing import Any

from .oauth_flow import OAUTH_MANAGER
from .service import (
    PoolConflict,
    PoolSaveError,
    StateUnavailable,
    _resolve_pool_target,
    activate_chat_model,
    balance_least_used,
    complete_oauth_login,
    get_pool_overview,
    import_accounts_from_file,
    park_account,
    promote_account,
    redeem_account_reset,
    refresh_quotas,
    remove_account,
    rename_account,
    reset_account_cooldown,
    set_pool_strategy,
    unpark_account,
    update_plugin_settings,
)


def _format_pct(value: Any) -> str:
    if isinstance(value, (int, float)):
        if 0 < value < 1:
            return "<1%"
        if 99 < value < 100:
            return ">99%"
        return f"{round(float(value))}%"
    return "n/a"


def format_pool_status_text(overview: dict[str, Any]) -> str:
    summary = overview["summary"]
    settings = overview["settings"]
    chat = overview.get("chat_model") or {}
    chat_part = (
        f" · main_chat={chat.get('provider') or 'auto'}/{chat.get('model') or 'unset'}"
        if chat
        else ""
    )
    reserve_parts = [f"{w}>={settings[f'reserve_{w}_pct']}%" for w in ("5h", "7d") if settings.get(f"reserve_{w}_enabled")]
    reserve_suffix = f" · reserve={','.join(reserve_parts)}" if reserve_parts else ""
    lines = [
        f"Codex Multi-Account Pool ({summary['eligible']}/{summary['enabled']} ready · {summary['total']} saved · strategy={overview['strategy']} · virtual_seats={'on' if settings['expose_account_providers'] else 'off'}{reserve_suffix}{chat_part})"
    ]
    expected = summary.get("next_slot")
    if expected:
        lines.append(f"  Next priority for {summary['model']}: #{expected} {summary['next_account_label']}")
    if overview.get("reset_blocked") == "parked":
        lines.append("  Auto Reset paused while an account is off.")
    if overview.get("reset_pending"):
        owner = overview.get("reset_owner_slot")
        if owner:
            lines.append(f"  Reset pending for #{owner}. Re-enable or reconnect it if needed, then refresh its quota.")
        else:
            lines.append("  Reset pending. Check quota before redeeming again.")
    accounts = overview["accounts"]
    if not accounts:
        lines.append("  No ChatGPT/Codex accounts connected yet. Run `hermes codex-pool login` or open Settings > Plugins > Codex Multi-Account.")
        return "\n".join(lines)

    for acc in accounts:
        q = acc["quota"]
        plan_part = f" [{acc['plan']}]" if acc["plan"] else ""
        email_part = f" <{acc['email']}>" if acc["email"] else ""
        seat_part = f" -> provider:{acc['virtual_provider_id']}" if acc["virtual_provider_id"] else ""
        status_label = acc["status"].upper()
        if acc.get("status_detail") == "quota_401":
            status_label = "HTTP 401 (sign in again)"
        elif acc["status"] == "ok" and acc.get("model_blocked"):
            status_label = f"RESTRICTED ({summary['model']})"
        elif q.get("uncertain") and acc["status"] == "ok":
            status_label = "QUOTA UNKNOWN"
        if acc["status"] == "quota_reserved":
            win = acc.get("status_detail") or ""
            floor = q.get("reserved_floor_pct")
            meta_parts = [f"{win} <={floor}%".strip() if floor is not None else win]
            if acc["cooldown_remaining_seconds"]:
                mins = max(1, acc["cooldown_remaining_seconds"] // 60)
                meta_parts.append(f"{mins}m")
            detail = ", ".join(part for part in meta_parts if part)
            status_label = f"RESERVED ({detail})" if detail else "RESERVED"
        elif acc["status"] == "quota_exhausted":
            win = f"{acc['status_detail']} " if acc.get("status_detail") else ""
            if acc["cooldown_remaining_seconds"]:
                mins = max(1, acc["cooldown_remaining_seconds"] // 60)
                status_label = f"QUOTA 0% ({win}{mins}m)"
            else:
                status_label = f"QUOTA 0% ({win.strip()})" if win else "QUOTA 0%"
        elif acc["status"] == "exhausted" and acc["cooldown_remaining_seconds"]:
            mins = max(1, acc["cooldown_remaining_seconds"] // 60)
            status_label = f"COOLDOWN ({mins}m)"
        session = "N/A" if q.get("session_applicable") is False else _format_pct(q.get("session_used_pct"))
        weekly = "N/A" if q.get("weekly_applicable") is False else _format_pct(q.get("weekly_used_pct"))
        banked = int(q.get("banked_resets") or 0)
        banked_part = f" · resets_banked:{banked}" if banked > 0 else ""
        lines.append(
            f"  #{acc['index']} {acc['label']}{plan_part}{email_part} · {status_label} · "
            f"Used 5h:{session} 7d:{weekly}{banked_part} · "
            f"reqs:{acc['request_count']} (id:{acc['id']}){seat_part}"
        )
        ping = acc.get("auto_ping", {})
        if ping.get("mode", "off") != "off":
            lines.append(f"    Auto-ping · {ping['mode']} · {ping['model']} · {ping.get('reason', 'waiting')} · attempts today {ping['today']}")
        for limit in acc.get("model_cooldowns", []):
            until = datetime.fromtimestamp(limit["until"]).astimezone().isoformat(timespec="minutes")
            detail = "plan restriction" if limit["kind"] == "entitlement" else f"until {until}"
            lines.append(f"    {limit['model']} · {detail}")
    return "\n".join(lines)


def _parse_login_flags(rest: list[str]) -> tuple[str, str, str, str | None]:
    flow = "device_code"
    label = ""
    reauth_target = ""
    idx = 0
    while idx < len(rest):
        tok = rest[idx]
        if tok in {"--browser", "-b"}:
            flow = "browser"
            idx += 1
        elif tok in {"--device", "-d"}:
            flow = "device_code"
            idx += 1
        elif tok in {"--label", "-l"}:
            if idx + 1 >= len(rest):
                return flow, label, reauth_target, "Missing value after --label."
            label = rest[idx + 1]
            idx += 2
        elif tok == "--reauth":
            if idx + 1 >= len(rest):
                return flow, label, reauth_target, "Missing account target after --reauth."
            reauth_target = rest[idx + 1]
            idx += 2
        elif not label and not tok.startswith("-"):
            label = tok
            idx += 1
        else:
            return flow, label, reauth_target, f"Unknown login option '{tok}'."

    target_entry_id = ""
    if reauth_target:
        _pool, _idx, entry, err = _resolve_pool_target(reauth_target)
        if entry is None:
            return flow, label, "", err or f"Account '{reauth_target}' not found."
        target_entry_id = entry.id
    return flow, label, target_entry_id, None


def _move_message(result, message):
    if not result["ok"]:
        return f"Error: {result['error']}"
    if result["data"].get("history_saved") is False:
        return "Priority changed. Could not save the history entry."
    return message.format(**result["data"])


def execute_pool_command_tokens(tokens: list[str], *, interactive_cli: bool = False) -> str:
    try:
        return _execute(tokens, interactive_cli=interactive_cli)
    except (StateUnavailable, PoolConflict, PoolSaveError) as exc:
        return f"Error: {exc}"


def _execute(tokens: list[str], *, interactive_cli: bool) -> str:
    action = tokens[0].lower() if tokens else "status"
    rest = tokens[1:]
    if action in {"refresh", "reset", "move"}:
        if any(not arg.strip() or arg.strip().startswith("-") for arg in rest):
            return f"Error: Invalid argument for {action}."
        if len(rest) > (1 if action == "refresh" else 2):
            return f"Error: Too many arguments for {action}."

    if action in {"status", "list", "ls"}:
        refresh = "--refresh" in rest or "-r" in rest
        overview = get_pool_overview(refresh_quota=refresh, force_quota=refresh)
        return format_pool_status_text(overview)

    if action in {"login", "add"}:
        flow, label, target_entry_id, parse_err = _parse_login_flags(rest)
        if parse_err:
            return f"Error: {parse_err}\nUsage: hermes codex-pool login [--browser|--device] [--label <name>] [--reauth <target>]"
        started = OAUTH_MANAGER.start_session(
            flow=flow,
            label=label,
            target_entry_id=target_entry_id,
            on_complete=complete_oauth_login,
        )
        if not started["ok"]:
            if (started.get("data") or {}).get("callback_error"):
                command = "hermes codex-pool" if interactive_cli else "/codex-pool"
                return f"Error: {started['error']} For Device Code, replace --browser with --device in {command} login and keep your other options."
            return f"Error: {started['error']}"
        sess = started["data"]
        if not interactive_cli:
            if sess["flow"] == "browser" and sess.get("authorize_url"):
                return (
                    f"Started Browser PKCE sign-in (session {sess['session_id']}).\n"
                    f"Open this link (Incognito window recommended for Account #2+):\n  {sess['authorize_url']}"
                )
            return (
                f"Started Device Code sign-in (session {sess['session_id']}):\n"
                f"  1. Open in Incognito/Private browser: {sess['verification_url']}\n"
                f"  2. Enter code: {sess['user_code']}\n"
                "Hermes will add the account to the pool automatically as soon as you approve."
            )

        if sess["flow"] == "browser" and sess.get("authorize_url"):
            print("Opening browser for ChatGPT PKCE sign-in (copy into Incognito if adding a second account):")
            print(f"  {sess['authorize_url']}\n")
            try:
                webbrowser.open(sess["authorize_url"])
            except Exception:
                pass
        else:
            print("Connect ChatGPT / Codex subscription to Hermes pool:")
            print(f"  1. Open URL (Incognito recommended for Account #2+): {sess['verification_url']}")
            print(f"  2. Enter one-time code: {sess['user_code']}\n")
        print("Waiting for OpenAI approval... (press Ctrl+C to cancel)")
        try:
            while True:
                latest = OAUTH_MANAGER.wait_for_session(sess["session_id"], timeout=1.0)
                if latest is None:
                    return "Error: OAuth session expired."
                if latest["status"] == "pending":
                    continue
                if latest["status"] == "approved":
                    overview = get_pool_overview(refresh_quota=False)
                    return f"{latest['message']}\n\n{format_pool_status_text(overview)}"
                if latest["status"] == "already_exists":
                    return f"Duplicate account: {latest['message']}"
                return f"Error: {latest.get('error') or latest.get('message') or 'Sign-in failed.'}"
        except KeyboardInterrupt:
            OAUTH_MANAGER.cancel_session(sess["session_id"])
            return "\nSign-in cancelled."

    if action in {"import-json", "import"}:
        label = ""
        reauth_target = ""
        file_path = ""
        idx = 0
        while idx < len(rest):
            tok = rest[idx]
            if tok in {"--label", "-l"}:
                if idx + 1 >= len(rest):
                    return "Error: Missing value after --label."
                label = rest[idx + 1]
                idx += 2
            elif tok == "--reauth":
                if idx + 1 >= len(rest):
                    return "Error: Missing account target after --reauth."
                reauth_target = rest[idx + 1]
                idx += 2
            elif not file_path and not tok.startswith("-"):
                file_path = tok
                idx += 1
            else:
                return f"Error: Unknown import-json option '{tok}'."
        if not file_path:
            return "Usage: /codex-pool import-json <file.json> [--label <name>] [--reauth <target>]"
        target_entry_id = ""
        if reauth_target:
            _pool, _idx, entry, err = _resolve_pool_target(reauth_target)
            if entry is None:
                return f"Error: {err}"
            target_entry_id = entry.id
        res = import_accounts_from_file(file_path, label=label, target_entry_id=target_entry_id)
        if not res.get("ok"):
            return f"Error: {res.get('error')}"
        info = res["data"]
        lines = [info["message"]]
        for item in info.get("results") or ():
            if item.get("outcome") == "error":
                lines.append(f"  - error: {item.get('error')}")
            else:
                lines.append(f"  - {item.get('outcome')}: {item.get('label')} ({item.get('email') or item.get('id')})")
        if info.get("added") or info.get("reauthenticated"):
            lines.append("")
            lines.append(format_pool_status_text(get_pool_overview(refresh_quota=False)))
        return "\n".join(lines)

    if action == "refresh":
        if rest:
            target = rest[0]
            _pool, _idx, entry, err = _resolve_pool_target(target)
            if entry is None:
                return f"Error: {err}"
            refresh_quotas(entry_id=entry.id, force=True)
            return format_pool_status_text(get_pool_overview(refresh_quota=False))
        res = get_pool_overview(refresh_quota=True, force_quota=True)
        return format_pool_status_text(res)

    if action == "balance":
        res = balance_least_used(refresh_if_stale=True)
        return _move_message(res, "{message}")

    if action in {"use", "promote"}:
        if not rest:
            return "Usage: /codex-pool use <id|label|#>"
        res = promote_account(rest[0], 0)
        return _move_message(res, "Promoted '{label}' to priority #1.")

    if action == "move":
        if len(rest) < 2:
            return "Usage: /codex-pool move <id|label|#> <slot_number>"
        try:
            slot_num = int(rest[1]) if rest[1].isdecimal() else 0
        except ValueError:
            slot_num = 0
        if slot_num < 1:
            return "Error: <slot_number> must be a positive integer."
        res = promote_account(rest[0], slot_num - 1, origin="move")
        return _move_message(res, "Moved '{label}' to slot #" + str(slot_num) + ".")

    if action == "activate":
        prov_arg = rest[0] if rest else "openai-codex"
        model_arg = rest[1] if len(rest) > 1 else ""
        res = activate_chat_model(provider=prov_arg, model=model_arg)
        return (
            f"Switched main chat model to {res['data']['provider']} / {res['data']['model']}."
            if res["ok"]
            else f"Error: {res['error']}"
        )

    if action == "park":
        if not rest:
            return "Usage: /codex-pool park <id|label|#>"
        res = park_account(rest[0])
        return f"Parked account {res['data']['id']}." if res["ok"] else f"Error: {res['error']}"

    if action == "unpark":
        if not rest:
            return "Usage: /codex-pool unpark <id|label|#>"
        res = unpark_account(rest[0])
        return f"Unparked account {res['data']['id']}." if res["ok"] else f"Error: {res['error']}"

    if action == "reset":
        target = rest[0] if rest else None
        res = reset_account_cooldown(target, model=rest[1] if len(rest) > 1 else None)
        return f"Cleared cooldown on {res['data']['cleared']} account(s)." if res["ok"] else f"Error: {res['error']}"

    if action in {"redeem-reset", "redeem"}:
        force = "--force" in rest or "-f" in rest
        positional = [t for t in rest if not t.startswith("-")]
        if not positional:
            return "Usage: /codex-pool redeem-reset <id|label|#> [--force]"
        res = redeem_account_reset(positional[0], force=force)
        return res["data"]["message"] if res["ok"] else f"Error: {res['error']}"

    if action == "rename":
        if len(rest) < 2:
            return "Usage: /codex-pool rename <id|label|#> <new-label>"
        res = rename_account(rest[0], " ".join(rest[1:]))
        return f"Renamed account to '{res['data']['label']}'." if res["ok"] else f"Error: {res['error']}"

    if action == "remove":
        if not rest:
            return "Usage: /codex-pool remove <id|label|#>"
        res = remove_account(rest[0])
        return f"Removed '{res['data']['label']}' from Codex pool." if res["ok"] else f"Error: {res['error']}"

    if action == "strategy":
        if not rest:
            return "Usage: /codex-pool strategy <fill_first|least_used|round_robin|random>"
        res = set_pool_strategy(rest[0])
        return f"Updated Codex pool strategy to '{res['data']['strategy']}'." if res["ok"] else f"Error: {res['error']}"

    if action == "providers":
        if not rest or rest[0].lower() not in {"on", "off", "true", "false"}:
            return "Usage: /codex-pool providers <on|off>"
        enabled = rest[0].lower() in {"on", "true"}
        res = update_plugin_settings({"expose_account_providers": enabled})
        if not res["ok"]:
            return f"Error: {res['error']}"
        return f"Per-account virtual model providers turned {'ON' if enabled else 'OFF'}."

    return (
        "Codex Multi-Account commands:\n"
        "  /codex-pool status [--refresh]\n"
        "  /codex-pool login [--browser|--device] [--label <name>] [--reauth <target>]\n"
        "  /codex-pool import-json <file.json> [--label <name>] [--reauth <target>]\n"
        "  /codex-pool refresh [id|label|#]\n"
        "  /codex-pool balance\n"
        "  /codex-pool use <id|label|#>\n"
        "  /codex-pool move <id|label|#> <slot_number>\n"
        "  /codex-pool activate [openai-codex|codex-<seat>] [model]\n"
        "  /codex-pool park <id|label|#> | unpark <id|label|#>\n"
        "  /codex-pool reset [id|label|#] [model]\n"
        "  /codex-pool redeem-reset <id|label|#> [--force]\n"
        "  /codex-pool rename <id|label|#> <new-label>\n"
        "  /codex-pool remove <id|label|#>\n"
        "  /codex-pool strategy <fill_first|least_used|round_robin|random>\n"
        "  /codex-pool providers <on|off>"
    )


def handle_slash_command(raw_args: str = "", **_kwargs: Any) -> str:
    try:
        tokens = [
            tok[1:-1] if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in {"'", '"'} else tok
            for tok in shlex.split(raw_args or "", posix=False)
        ]
    except ValueError:
        return "Error: Unmatched quotes in command."
    return execute_pool_command_tokens(tokens, interactive_cli=False)


def setup_cli_subparser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "tokens",
        nargs=argparse.REMAINDER,
        help="Subcommand: status [--refresh] | login [--browser|--device] [--label <name>] | import-json <file.json> [--label <name>] | refresh [target] | balance | use <target> | move <target> <slot> | activate [provider] [model] | park <target> | unpark <target> | reset [target] [model] | redeem-reset <target> [--force] | rename <target> <label> | remove <target> | strategy <name> | providers <on|off>",
    )


def handle_cli_command(args: argparse.Namespace) -> None:
    tokens = list(getattr(args, "tokens", None) or [])
    print(execute_pool_command_tokens(tokens, interactive_cli=True))
