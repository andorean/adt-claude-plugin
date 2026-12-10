"""Local .adt-sync tracking and 3-way merge helpers for `trx pull` / `trx push`."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .errors import CLIError

SYNC_DIR_NAME = ".adt-sync"
_IGNORED_DIRS = frozenset({
    ".adt-sync",
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".venv",
    "venv",
    "node_modules",
})


def scan_namespace_files(ns_dir: Path) -> Dict[str, bytes]:
    """Read editable files under a TRX namespace directory (excluding `.adt-sync/`, `.git/`, etc.)."""
    files: Dict[str, bytes] = {}
    if not ns_dir.is_dir():
        return files
    for dirpath, dirnames, filenames in os.walk(ns_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS)
        for fname in sorted(filenames):
            if fname in (".DS_Store", ".gitignore"):
                continue
            full = Path(dirpath) / fname
            if not full.is_file() or full.is_symlink():
                continue
            files[full.relative_to(ns_dir).as_posix()] = full.read_bytes()
    return files


def load_sync_state(ns_dir: Path) -> Dict[str, Any]:
    sf = ns_dir / SYNC_DIR_NAME / "state.json"
    if not sf.is_file():
        return {}
    try:
        data = json.loads(sf.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_sync_base(ns_dir: Path) -> Dict[str, bytes]:
    base_dir = ns_dir / SYNC_DIR_NAME / "base"
    if not base_dir.is_dir():
        return {}
    out: Dict[str, bytes] = {}
    for path in sorted(base_dir.rglob("*")):
        if path.is_file() and not path.is_symlink():
            out[path.relative_to(base_dir).as_posix()] = path.read_bytes()
    return out


def target_key(server: str, namespace_id: str) -> str:
    return f"{server.rstrip('/')}|{namespace_id}"


def load_target_version(ns_dir: Path, server: str, namespace_id: str) -> int | None:
    state = load_sync_state(ns_dir)
    targets = state.get("targets")
    if isinstance(targets, dict):
        entry = targets.get(target_key(server, namespace_id))
        if isinstance(entry, dict) and entry.get("version") is not None:
            return int(entry["version"])
    if (
        str(state.get("server") or "").rstrip("/") == server.rstrip("/")
        and str(state.get("namespace_id") or "") == namespace_id
        and state.get("version") is not None
    ):
        return int(state["version"])
    return None


def save_sync_state(
    ns_dir: Path,
    *,
    server: str,
    namespace_id: str,
    version: int,
    files: Dict[str, bytes],
) -> None:
    sync_dir = ns_dir / SYNC_DIR_NAME
    base_dir = sync_dir / "base"
    prev = load_sync_state(ns_dir)
    targets = dict(prev.get("targets") or {}) if isinstance(prev.get("targets"), dict) else {}
    if base_dir.exists():
        shutil.rmtree(base_dir, ignore_errors=True)
    base_dir.mkdir(parents=True, exist_ok=True)
    file_hashes: Dict[str, str] = {}
    for rel, content in sorted(files.items()):
        dest = base_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        file_hashes[rel] = hashlib.sha256(content).hexdigest()
    srv_clean = server.rstrip("/")
    targets[target_key(srv_clean, namespace_id)] = {
        "server": srv_clean,
        "namespace_id": namespace_id,
        "version": int(version),
    }
    state = {
        "server": srv_clean,
        "namespace_id": namespace_id,
        "version": int(version),
        "targets": targets,
        "files": file_hashes,
    }
    (sync_dir / "state.json").write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def three_way_merge(
    base_bytes: bytes,
    local_bytes: bytes,
    remote_bytes: bytes,
    *,
    local_label: str = "local",
    remote_label: str = "remote",
) -> Tuple[bytes, bool]:
    """Merge local & remote against base. Returns `(merged_bytes, has_conflict)`."""
    if local_bytes == remote_bytes:
        return local_bytes, False
    if local_bytes == base_bytes:
        return remote_bytes, False
    if remote_bytes == base_bytes:
        return local_bytes, False
    if b"\x00" in base_bytes or b"\x00" in local_bytes or b"\x00" in remote_bytes:
        return local_bytes, True

    git_bin = shutil.which("git")
    if git_bin:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            lf, bf, rf = t / "local", t / "base", t / "remote"
            lf.write_bytes(local_bytes)
            bf.write_bytes(base_bytes)
            rf.write_bytes(remote_bytes)
            proc = subprocess.run(
                [git_bin, "merge-file", "-p", "-L", local_label, "-L", "base", "-L", remote_label, str(lf), str(bf), str(rf)],
                capture_output=True,
                check=False,
            )
            if proc.returncode >= 0:
                return proc.stdout, proc.returncode > 0

    local_txt = local_bytes.decode("utf-8", errors="replace")
    remote_txt = remote_bytes.decode("utf-8", errors="replace")
    if local_txt and not local_txt.endswith("\n"):
        local_txt += "\n"
    if remote_txt and not remote_txt.endswith("\n"):
        remote_txt += "\n"
    merged = (
        f"<<<<<<< {local_label}\n"
        f"{local_txt}"
        f"=======\n"
        f"{remote_txt}"
        f">>>>>>> {remote_label}\n"
    ).encode("utf-8")
    return merged, True


def apply_pull_to_dir(
    target_dir: Path,
    remote_files: Dict[str, bytes],
    *,
    server: str,
    namespace_id: str,
    version: int,
    merge: bool = False,
    force: bool = False,
) -> Tuple[List[str], List[str]]:
    """Apply pulled namespace files safely into `target_dir`. Returns `(merged_paths, conflict_paths)`."""
    local_files = scan_namespace_files(target_dir)
    base_files = load_sync_base(target_dir)
    has_sync = bool(load_sync_state(target_dir))

    dirty_paths: List[str] = []
    if local_files:
        if not has_sync:
            dirty_paths = sorted(local_files.keys())
        else:
            for p in sorted(set(local_files.keys()) | set(base_files.keys())):
                if local_files.get(p) != base_files.get(p):
                    dirty_paths.append(p)

    if dirty_paths and not merge and not force:
        preview = "\n".join(f"  - {p}" for p in dirty_paths[:20])
        raise CLIError(
            f"Destination {target_dir} has local modifications or untracked files ({len(dirty_paths)} file(s)):\n"
            f"{preview}\n"
            "Pass --merge for 3-way merge, --force to overwrite, or choose an empty --dir."
        )

    target_dir.mkdir(parents=True, exist_ok=True)
    merged_paths: List[str] = []
    conflicts: List[str] = []

    if merge and dirty_paths:
        all_paths = sorted(set(base_files.keys()) | set(local_files.keys()) | set(remote_files.keys()))
        remote_label = f"remote(v{version})"
        for rel in all_paths:
            in_base = rel in base_files
            in_local = rel in local_files
            in_remote = rel in remote_files
            dest = target_dir / rel

            if in_local and in_remote:
                merged, is_conflict = three_way_merge(
                    base_files.get(rel, b""),
                    local_files[rel],
                    remote_files[rel],
                    local_label="local",
                    remote_label=remote_label,
                )
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(merged)
                if is_conflict:
                    conflicts.append(rel)
                elif merged != local_files[rel]:
                    merged_paths.append(rel)
            elif in_remote and not in_local:
                if in_base and base_files[rel] != remote_files[rel]:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(remote_files[rel])
                    conflicts.append(rel)
                elif not in_base:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(remote_files[rel])
                    merged_paths.append(rel)
            elif in_local and not in_remote:
                if in_base and local_files[rel] == base_files[rel]:
                    try:
                        dest.unlink()
                    except OSError:
                        pass
                    merged_paths.append(rel)
                elif in_base and local_files[rel] != base_files[rel]:
                    conflicts.append(rel)
    else:
        for rel in set(base_files.keys()) - set(remote_files.keys()):
            old_file = target_dir / rel
            if old_file.is_file():
                try:
                    old_file.unlink()
                except OSError:
                    pass
        for rel, content in sorted(remote_files.items()):
            dest = target_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)

    save_sync_state(
        target_dir,
        server=server,
        namespace_id=namespace_id,
        version=version,
        files=remote_files,
    )
    return merged_paths, conflicts
