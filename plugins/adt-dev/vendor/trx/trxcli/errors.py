"""Shared constants, error type, and URL/env/duration helpers for the Python TRX2 CLI."""

from __future__ import annotations

import argparse
import math
import os
import re
import urllib.parse

VERSION = "dev-py"

TOKEN_FILE_ENV = "TRX_TOKEN_FILE"
DEFAULT_ISSUER_URL = "https://iam.andorean.com/realms/adt-control"
DEFAULT_CLIENT_ID = "trx-cli"
DEFAULT_LOGIN_SCOPES = "openid email profile"
DEFAULT_PERMISSION_CLIENTS = "adt-control,trx"
VALID_TARGET_CONNECTOR_TYPES = frozenset({"SENDER", "ADDRESS", "KUBERNETES", "AGENT"})

_ACL_PREFIXES = ("perm/", "svc/", "user/", "public/", "public_perm/")


def parse_acl_entries(raw: str) -> list[str]:
    """Parse comma-separated ACL entries, preserving perm/, svc/, user/, public/, public_perm/ prefixes."""
    out: list[str] = []
    for part in (raw or "").split(","):
        entry = part.strip()
        if not entry:
            continue
        if not entry.startswith(_ACL_PREFIXES):
            entry = f"perm/{entry}"
        out.append(entry)
    return out

_DURATION_TOKEN_RE = re.compile(r"(\d+(?:\.\d+)?)(ns|us|µs|ms|s|m|h)")
_DURATION_UNIT_SCALE = {
    "ns": 1e-9,
    "us": 1e-6,
    "µs": 1e-6,
    "ms": 1e-3,
    "s": 1.0,
    "m": 60.0,
    "h": 3600.0,
}


class CLIError(Exception):
    """User-facing CLI failure that causes the process to exit with status 1."""


def env_first(*keys_and_fallback: str) -> str:
    """Return the first non-empty trimmed environment variable, or the trailing fallback."""
    if not keys_and_fallback:
        return ""
    fallback = keys_and_fallback[-1]
    for key in keys_and_fallback[:-1]:
        val = os.environ.get(key, "").strip()
        if val:
            return val
    return fallback


def default_server_url() -> str:
    return env_first("TRX_SERVER", "TRX_SERVER_URL", "http://localhost:8000")


def default_worker_url() -> str:
    return env_first("TRX_WORKER", "TRX_WORKER_URL", "http://localhost:8001")


def clean_base_url(raw: str) -> str:
    return raw.strip().rstrip("/")


def quote_path_segment(seg: str) -> str:
    """URL-encode a single path segment while keeping readable safe characters."""
    return urllib.parse.quote(seg, safe=":@-._~")


def parse_duration_seconds(raw: str) -> float:
    """Parse either numeric seconds (`180`, `10.5`) or Go durations (`3m`, `1m30s`, `500ms`)."""
    s = raw.strip()
    if not s:
        raise argparse.ArgumentTypeError("timeout cannot be empty")
    try:
        val = float(s)
        if not math.isfinite(val) or val <= 0:
            raise argparse.ArgumentTypeError(f"timeout must be positive: {raw!r}")
        return val
    except ValueError:
        pass

    pos = 0
    total = 0.0
    while pos < len(s):
        m = _DURATION_TOKEN_RE.match(s, pos)
        if not m:
            raise argparse.ArgumentTypeError(
                f"invalid duration {raw!r} (expected e.g. 3m, 30s, or 180)"
            )
        total += float(m.group(1)) * _DURATION_UNIT_SCALE[m.group(2)]
        pos = m.end()
    if total <= 0:
        raise argparse.ArgumentTypeError(f"timeout must be positive: {raw!r}")
    return total
