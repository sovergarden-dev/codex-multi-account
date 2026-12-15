"""Sync runtime files from this repository into a local Hermes installation and verify SHA-256 parity."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_ID = "codex-multi-account"

RUNTIME_REL_PATHS: tuple[str, ...] = (
    "plugin.yaml",
    "__init__.py",
    "README.md",
    "CHANGELOG.md",
    "LICENSE",
    "codex_pool/__init__.py",
    "codex_pool/availability.py",
    "codex_pool/auto_ping.py",
    "codex_pool/commands.py",
    "codex_pool/jwt_meta.py",
    "codex_pool/oauth_flow.py",
    "codex_pool/ping_schedule.py",
    "codex_pool/service.py",
    "codex_pool/virtual_providers.py",
    "dashboard/manifest.json",
    "dashboard/plugin_api.py",
    "desktop/plugin.js",
)


def _default_hermes_home() -> Path:
    env_home = os.environ.get("HERMES_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser()
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            return Path(local_app) / "hermes"
    return Path.home() / ".hermes"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stage_and_install(home: Path, agent: Path, desktop: Path) -> None:
    files = {agent / rel: REPO_ROOT / rel for rel in RUNTIME_REL_PATHS}
    files[desktop / "plugin.js"] = REPO_ROOT / "desktop" / "plugin.js"
    marker = desktop / ".hermes-package.json"
    if marker.is_symlink() or not marker.resolve().is_relative_to(home):
        raise ValueError(f"Invalid Desktop package marker: {marker}")
    if marker.exists():
        try:
            metadata = json.loads(marker.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read Desktop package marker {marker}: {exc}") from exc
        if not isinstance(metadata, dict) or metadata.get("package") != PLUGIN_ID:
            raise ValueError(f"Expected package '{PLUGIN_ID}' in {marker}. Check the Desktop plugin folder.")
    else:
        files[marker] = None
    for dest, source in files.items():
        if source and not source.is_file():
            raise FileNotFoundError(source)
        if not dest.resolve().is_relative_to(home) or dest.is_symlink():
            raise ValueError(f"Invalid plugin destination: {dest}")
        if dest.exists() and not dest.is_file():
            raise IsADirectoryError(dest)

    stage = Path(tempfile.mkdtemp(prefix=".codex-pool-sync-", dir=home))
    installed = []
    originals = {}
    expected = {}
    keep_recovery = False
    try:
        for dest, source in files.items():
            rel = dest.relative_to(home)
            ready = stage / "new" / rel
            ready.parent.mkdir(parents=True, exist_ok=True)
            if source is None:
                ready.write_text(json.dumps({"package": PLUGIN_ID}, indent=2) + "\n", encoding="utf-8")
                expected[dest] = _sha256(ready)
            else:
                expected[dest] = _sha256(source)
                shutil.copy2(source, ready)
                if _sha256(ready) != expected[dest]:
                    raise OSError(f"Staged file differs from its source: {rel}")
            if dest.exists():
                old = stage / "previous" / rel
                old.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, old)
                originals[dest] = old

        for dest in files:
            if dest in originals and _sha256(originals[dest]) == expected[dest]:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(stage / "new" / dest.relative_to(home), dest)
            installed.append(dest)
        for dest, digest in expected.items():
            if _sha256(dest) != digest:
                raise OSError(f"Installed file differs from its source: {dest.relative_to(home)}")
    except BaseException as exc:
        failures = []
        for dest in reversed(installed):
            try:
                if dest in originals:
                    os.replace(originals[dest], dest)
                else:
                    dest.unlink(missing_ok=True)
            except OSError:
                failures.append(str(dest.relative_to(home)))
        if failures:
            keep_recovery = True
            raise OSError(f"Restore these files from {stage / 'previous'}: {failures}") from exc
        raise
    finally:
        if not keep_recovery:
            shutil.rmtree(stage)


def sync_to_hermes(hermes_home: Path) -> dict[str, object]:
    home = hermes_home.resolve()
    home.mkdir(parents=True, exist_ok=True)
    agent_target = home / "plugins" / PLUGIN_ID
    desktop_target = home / "desktop-plugins" / PLUGIN_ID
    lock_dir = home / "plugin-data" / PLUGIN_ID
    lock_dir.mkdir(parents=True, exist_ok=True)
    with (lock_dir / "install.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        _stage_and_install(home, agent_target, desktop_target)
    return {
        "hermes_home": str(home),
        "agent_target": str(agent_target),
        "desktop_target": str(desktop_target),
        "files_synced": len(RUNTIME_REL_PATHS),
        "mismatches": [],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync codex-multi-account to local Hermes installation.")
    parser.add_argument("--hermes-home", default="", help="Override HERMES_HOME target directory")
    args = parser.parse_args()
    home = Path(args.hermes_home).expanduser() if args.hermes_home else _default_hermes_home()
    report = sync_to_hermes(home)
    print(json.dumps(report, indent=2))
    return 1 if report["mismatches"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
