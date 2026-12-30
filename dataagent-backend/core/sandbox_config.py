"""Resolve trusted control-plane paths into Docker daemon mount sources."""
from __future__ import annotations

from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from core.experience import INJECTION_FOLDER

_SAFE_FOLDER_RE = re.compile(r"^[\w-]+$")


@lru_cache(maxsize=8)
def _discover_mount_root(cli: str, own_id: str) -> list[dict[str, Any]]:
    try:
        inspected = subprocess.run([cli, "inspect", own_id], check=True, capture_output=True, text=True, timeout=15)
        return json.loads(inspected.stdout)[0]["Mounts"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError) as exc:
        raise RuntimeError("SANDBOX_UNAVAILABLE: cannot inspect backend container mounts") from exc


def _running_in_container() -> bool:
    return Path("/.dockerenv").exists() or bool(os.environ.get("DATAAGENT_CONTAINER_ID"))


def backend_mounts() -> list[dict[str, Any]]:
    if not _running_in_container():
        return []
    own_id = os.environ.get("DATAAGENT_CONTAINER_ID") or os.environ.get("HOSTNAME", "")
    return _discover_mount_root("docker", own_id)


def pip_env(cfg: Any) -> dict[str, str]:
    """Runtime pip settings for the sandbox; unset values keep pip's default."""
    values = {"PIP_INDEX_URL": getattr(cfg, "dataagent_sandbox_pip_index_url", ""),
              "PIP_TRUSTED_HOST": getattr(cfg, "dataagent_sandbox_pip_trusted_host", "")}
    return {key: value for key, value in values.items() if value}


def _sync_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    src_entries = {p.name: p for p in src.iterdir() if p.name != "__pycache__"}
    for existing in list(dst.iterdir()):
        if existing.name not in src_entries:
            shutil.rmtree(existing) if existing.is_dir() and not existing.is_symlink() else existing.unlink()
    for name, item in src_entries.items():
        target = dst / name
        if item.is_dir():
            if target.exists() and not target.is_dir():
                target.unlink()
            _sync_tree(item, target)
        elif item.is_file():
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            st = item.stat()
            if target.is_file() and not target.is_symlink():
                tst = target.stat()
                if tst.st_size == st.st_size and int(tst.st_mtime_ns) == int(st.st_mtime_ns):
                    continue
            shutil.copy2(item, target)


def sync_topic_skills_dir(
    skills_dir: Path,
    enabled_roots: dict[str, str],
    experience_files: dict[str, str] | None = None,
) -> Path:
    """Populate the stable host /opt/skills directory inside a topic lease."""
    skills_dir.mkdir(parents=True, exist_ok=True)
    desired = set(enabled_roots)
    if experience_files:
        desired.add(INJECTION_FOLDER)
    for folder in desired:
        if not _SAFE_FOLDER_RE.fullmatch(folder):
            raise ValueError(f"Invalid skill folder name: {folder}")
    for existing in list(skills_dir.iterdir()):
        if existing.name not in desired:
            shutil.rmtree(existing) if existing.is_dir() and not existing.is_symlink() else existing.unlink()
    for folder, root in enabled_roots.items():
        _sync_tree(Path(root).resolve(), skills_dir / folder)
    if experience_files:
        exp_dir = skills_dir / INJECTION_FOLDER
        exp_dir.mkdir(parents=True, exist_ok=True)
        for existing in list(exp_dir.iterdir()):
            if existing.name not in experience_files:
                shutil.rmtree(existing) if existing.is_dir() and not existing.is_symlink() else existing.unlink()
        for name, content in experience_files.items():
            target = exp_dir / name
            if not target.is_file() or target.read_text(encoding="utf-8") != content:
                target.write_text(content, encoding="utf-8")
    return skills_dir


def build_sandbox_config(
    cfg: Any, *, run_id: str, workspace: Path, env: dict[str, str],
    known_sandbox_id: str | None = None, has_skills: bool = False,
) -> tuple[dict[str, Any], Path]:
    cli = "docker"
    if not shutil.which(cli):
        raise RuntimeError("SANDBOX_UNAVAILABLE: Docker CLI missing")
    in_container = _running_in_container()
    mounts = [m for m in backend_mounts() if str(m.get("Source") or "").startswith("/")]

    def source(local: Path) -> str:
        local = local.resolve()
        if not in_container:
            return str(local)
        for mount in sorted(mounts, key=lambda m: len(m["Destination"]), reverse=True):
            destination = Path(mount["Destination"])
            if local.is_relative_to(destination):
                return str(Path(mount["Source"]) / local.relative_to(destination))
        raise ValueError(f"No daemon-visible mount source for {local}")

    results = workspace.parent / "results"
    skills_dir = workspace.parent / "skills"
    workspace.mkdir(parents=True, exist_ok=True)
    results.mkdir(parents=True, exist_ok=True)
    skills_dir.mkdir(parents=True, exist_ok=True)
    return {
        "provider": "docker", "runId": run_id, "knownSandboxId": known_sandbox_id,
        "image": cfg.dataagent_sandbox_image or "oda-sandbox:latest", "cli": cli,
        "uid": os.getuid(), "gid": os.getgid(),
        "memory": cfg.dataagent_sandbox_memory, "cpus": cfg.dataagent_sandbox_cpus,
        "pidsLimit": cfg.dataagent_sandbox_pids_limit,
        "networkEnabled": cfg.dataagent_sandbox_network_enabled,
        "networkMode": getattr(cfg, "dataagent_sandbox_network_mode", "bridge"),
        "workspaceSource": source(workspace), "resultsSource": source(results),
        "skillsSource": source(skills_dir), "hasSkills": bool(has_skills),
        "env": {**pip_env(cfg), **env},
    }, results
