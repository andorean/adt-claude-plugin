"""TRX Secrets V3 (trx.andorean.com/v2) slot-first CLI subcommands and validation helpers."""

from __future__ import annotations

import argparse
import getpass
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional, TextIO

from .auth import load_active_token
from .errors import CLIError, clean_base_url, default_server_url, quote_path_segment
from .http_client import check_success, http_request

MAX_SECRET_VALUE_BYTES = 1 << 20  # 1 MiB

RESERVED_SLOT_NAMES = frozenset(
    {"user", "users", "org", "orgs", "global", "vars", "audit", "public-key"}
)

_ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")
_ENTRY_KEY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
_SLOT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_V2_GROUP_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

_BLOCKED_ENV_KEYS = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CONFIG_DIR",
        "INTERNAL_AGENT_TOKEN",
        "TRX_TOKEN_FILE",
        "TRX_TOKEN_DIR",
        "TRX_ACCESS_TOKEN",
        "TRX_CONNECTOR_PROXY_TOKEN_FILE",
        "TRX_CLIENT_SECRET",
        "TRX_PASSWORD",
        "ADT_CLI_TOKEN",
        "ADT_CLI_TOKEN_FILE",
        "ADT_CLI_TOKEN_DIR",
        "CONTROL_PLANE_DATABASE_URL",
        "DATA_PLANE_DATABASE_URL",
        "SECRETS_DATABASE_URL",
        "PATH",
        "HOME",
        "USER",
        "SHELL",
        "TMPDIR",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "PYTHONUSERBASE",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "ORG_ID",
        "POD_NAME",
    }
)

_BLOCKED_ENV_PREFIXES = (
    "CLAUDE_CODE_OAUTH_TOKEN_",
    "ANTHROPIC_",
    "TRX_SECRETS_",
    "TRX_TOKEN_",
    "ADT_CLI_TOKEN_",
    "DYLD_",
    "PIP_",
)


def validate_env_key(name: str) -> Optional[str]:
    if not name:
        return "env var name must not be empty"
    if len(name) > 128:
        return f"env var name {name!r} exceeds 128 characters"
    if not _ENV_KEY_RE.match(name):
        return f"env var name {name!r} must match ^[A-Z][A-Z0-9_]{{0,127}}$"
    return None


def validate_slot_name(name: str) -> Optional[str]:
    if not name:
        return "slot name must not be empty"
    if len(name) > 64:
        return f"slot name {name!r} exceeds 64 characters"
    if not _SLOT_NAME_RE.match(name):
        return f"slot name {name!r} must match ^[a-z][a-z0-9_]{{0,63}}$"
    if name in RESERVED_SLOT_NAMES:
        return f"slot name {name!r} is reserved"
    return None


def validate_v2_group_name(name: str) -> Optional[str]:
    if not name:
        return "group name must not be empty"
    if len(name) > 64:
        return f"group name {name!r} exceeds 64 characters"
    if ".." in name or not _V2_GROUP_NAME_RE.match(name):
        return f"group name {name!r} must match ^[a-z0-9][a-z0-9._-]{{0,63}}$"
    return None


def validate_entry_key(key: str) -> Optional[str]:
    if not key:
        return "entry key must not be empty"
    if len(key) > 128:
        return f"entry key {key!r} exceeds 128 characters"
    if ".." in key or not _ENTRY_KEY_RE.match(key):
        return f"entry key {key!r} must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{{0,127}}$"
    return None


def is_blocked_env_key(key: str) -> bool:
    k = (key or "").strip().upper()
    if not k:
        return True
    if k in _BLOCKED_ENV_KEYS:
        return True
    return any(k.startswith(pref) for pref in _BLOCKED_ENV_PREFIXES)


def _pretty_print_json(body: bytes, stdout: TextIO) -> None:
    text = body.decode("utf-8", errors="replace").strip()
    if not text:
        return
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        print(text, file=stdout)
        return
    print(json.dumps(parsed, indent=2), file=stdout)


def _trim_single_trailing_newline(data: bytes) -> bytes:
    if data.endswith(b"\r\n"):
        return data[:-2]
    if data.endswith(b"\n"):
        return data[:-1]
    return data


def _json_request(method: str, endpoint: str, payload: Optional[Dict[str, Any]], stdout: TextIO) -> None:
    token, active_file = load_active_token()
    raw_body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else None
    status, status_text, body = http_request(method, endpoint, body=raw_body, headers=headers, token=token)
    ok = check_success(status, status_text, body, active_file)
    if ok.strip():
        _pretty_print_json(ok, stdout)
    else:
        stdout.write('{"status": "ok"}\n')


def _read_secret_value(args: argparse.Namespace, stdin: TextIO, label: str) -> bytes:
    has_val = args.value is not None
    has_file = bool((args.value_file or "").strip())
    has_stdin = bool(args.value_stdin)
    sources = int(has_val) + int(has_file) + int(has_stdin)

    if sources > 1:
        raise CLIError(
            "specify at most one value source: --stdin, --value-file <path>, or --value <str>"
        )
    if sources == 0:
        if hasattr(stdin, "isatty") and stdin.isatty() and stdin is sys.stdin:
            entered = getpass.getpass(f"Secret value for {label}: ")
            raw_val = entered.encode("utf-8")
        else:
            raise CLIError(
                "specify a value source: --stdin, --value-file <path>, or --value <str>"
            )
    elif has_val:
        raw_val = str(args.value).encode("utf-8")
    elif has_stdin or (args.value_file or "").strip() == "-":
        raw_text = stdin.read()
        raw_val = raw_text.encode("utf-8") if isinstance(raw_text, str) else bytes(raw_text)
        if not args.raw:
            raw_val = _trim_single_trailing_newline(raw_val)
    else:
        try:
            raw_val = Path(args.value_file.strip()).read_bytes()
        except OSError as exc:
            raise CLIError(f"reading --value-file: {exc}") from exc
        if not args.raw:
            raw_val = _trim_single_trailing_newline(raw_val)

    if len(raw_val) > MAX_SECRET_VALUE_BYTES:
        raise CLIError(f"secret payload exceeds {MAX_SECRET_VALUE_BYTES}-byte limit")
    return raw_val


def _escape_path_segments(raw: str) -> str:
    parts = [p for p in (raw or "").strip().strip("/").split("/") if p]
    return "/".join(quote_path_segment(p) for p in parts)


def cmd_secrets_public_key(args: argparse.Namespace, stdout: TextIO) -> None:
    endpoint = f"{clean_base_url(args.server)}/v1/secrets/public-key"
    token, active_file = load_active_token()
    status, status_text, body = http_request("GET", endpoint, token=token)
    ok = check_success(status, status_text, body, active_file)
    _pretty_print_json(ok, stdout)


def cmd_secrets_v2_slots(args: argparse.Namespace, stdout: TextIO) -> None:
    base = clean_base_url(args.server)
    _json_request("GET", f"{base}/v1/secret-slots", None, stdout)


def cmd_secrets_v2_list(args: argparse.Namespace, stdout: TextIO) -> None:
    target = (getattr(args, "path_flag", "") or getattr(args, "path", "") or "").strip().strip("/")
    if not target:
        raise CLIError("slot path is required (e.g. org/andorean/login_idp)")
    base = clean_base_url(args.server)
    _json_request("GET", f"{base}/v1/secrets/{_escape_path_segments(target)}", None, stdout)


def cmd_secrets_v2_get(args: argparse.Namespace, stdout: TextIO) -> None:
    target = (getattr(args, "path_flag", "") or getattr(args, "path", "") or "").strip().strip("/")
    if not target:
        raise CLIError("group path is required (e.g. org/andorean/login_idp/microsoft_teams)")
    base = clean_base_url(args.server)
    _json_request("GET", f"{base}/v1/secrets/{_escape_path_segments(target)}", None, stdout)


def cmd_secrets_v2_put(args: argparse.Namespace, stdout: TextIO) -> None:
    target = (getattr(args, "path_flag", "") or getattr(args, "path", "") or "").strip().strip("/")
    if not target:
        raise CLIError("group path is required (e.g. org/andorean/login_idp/microsoft_teams)")
    payload: Dict[str, Any] = {}
    if (args.description or "").strip():
        payload["description"] = args.description.strip()
    read_restr = list(args.restrict_read or [])
    write_restr = list(args.restrict_write or [])
    if read_restr or write_restr:
        payload["restrictions"] = {"read": read_restr, "write": write_restr}
    vars_list = list(args.var or [])
    if vars_list:
        vars_map: Dict[str, Any] = {}
        for kv in vars_list:
            if "=" not in kv:
                raise CLIError(f"invalid --var {kv!r} (expected KEY=VALUE)")
            k, v = kv.split("=", 1)
            k = k.strip()
            if not k:
                raise CLIError(f"invalid --var {kv!r} (expected KEY=VALUE)")
            vars_map[k] = v
        payload["vars"] = vars_map
    base = clean_base_url(args.server)
    _json_request("PUT", f"{base}/v1/secrets/{_escape_path_segments(target)}", payload, stdout)


def cmd_secrets_v2_set(args: argparse.Namespace, stdin: TextIO, stdout: TextIO) -> None:
    target = (getattr(args, "path_flag", "") or getattr(args, "path", "") or "").strip().strip("/")
    vname = (getattr(args, "var_flag", "") or getattr(args, "var_name", "") or "").strip()
    if not target or not vname:
        raise CLIError("group path and variable name are required")
    val_arg = getattr(args, "value", None)
    if val_arg is None and getattr(args, "value_pos", None) is not None:
        val_arg = args.value_pos
    val_ns = argparse.Namespace(
        value=val_arg,
        value_file=getattr(args, "value_file", ""),
        value_stdin=bool(getattr(args, "stdin", False) or getattr(args, "value_stdin", False)),
        raw=bool(getattr(args, "raw", False)),
    )
    raw_val = _read_secret_value(val_ns, stdin, f"{target}/{vname}")
    base = clean_base_url(args.server)
    _json_request(
        "PUT",
        f"{base}/v1/secrets/{_escape_path_segments(target)}/vars/{quote_path_segment(vname)}",
        {"value": raw_val.decode("utf-8")},
        stdout,
    )


def cmd_secrets_v2_delete(args: argparse.Namespace, stdout: TextIO) -> None:
    target = (getattr(args, "path_flag", "") or getattr(args, "path", "") or "").strip().strip("/")
    if not target:
        raise CLIError("group path is required")
    base = clean_base_url(args.server)
    ep = f"{base}/v1/secrets/{_escape_path_segments(target)}"
    if args.purge:
        ep += "?purge=true"
    _json_request("DELETE", ep, None, stdout)


def cmd_secrets_v2_resolve(args: argparse.Namespace, stdout: TextIO) -> None:
    target = (getattr(args, "path_flag", "") or getattr(args, "path", "") or "").strip().strip("/")
    if not target:
        raise CLIError("group path is required")
    base = clean_base_url(args.server)
    _json_request("POST", f"{base}/v1/secrets/{_escape_path_segments(target)}:resolve", None, stdout)


def cmd_secrets_v2_audit(args: argparse.Namespace, stdout: TextIO) -> None:
    target = (getattr(args, "path_flag", "") or getattr(args, "path", "") or "").strip().strip("/")
    if not target:
        raise CLIError("group path is required")
    base = clean_base_url(args.server)
    _json_request(
        "GET",
        f"{base}/v1/secrets/{_escape_path_segments(target)}/audit?limit={int(args.limit)}",
        None,
        stdout,
    )


def register_secrets_subparser(subparsers: argparse._SubParsersAction) -> None:
    p_sec = subparsers.add_parser(
        "secrets",
        help="manage TRX secrets (slots, list, get, put, set, delete, resolve, audit, public-key)",
    )
    sec_sub = p_sec.add_subparsers(dest="secrets_command")

    p_v2_slots = sec_sub.add_parser("slots", help="list active v2 secret slots for this deployment")
    p_v2_slots.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_list = sec_sub.add_parser("list", help="list secret groups under a slot path")
    p_v2_list.add_argument("path", nargs="?", default="", help="slot path (e.g. org/andorean/login_idp)")
    p_v2_list.add_argument("--path", dest="path_flag", default="", help="slot path")
    p_v2_list.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_get = sec_sub.add_parser("get", help="get metadata for a secret group")
    p_v2_get.add_argument("path", nargs="?", default="", help="group path (e.g. org/andorean/login_idp/microsoft_teams)")
    p_v2_get.add_argument("--path", dest="path_flag", default="", help="group path")
    p_v2_get.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_put = sec_sub.add_parser("put", help="create or update a secret group and variables")
    p_v2_put.add_argument("path", nargs="?", default="", help="group path")
    p_v2_put.add_argument("--path", dest="path_flag", default="", help="group path")
    p_v2_put.add_argument("--description", default="", help="optional group description")
    p_v2_put.add_argument("--var", action="append", default=[], help="variable assignment KEY=VALUE (repeatable)")
    p_v2_put.add_argument("--restrict-read", action="append", default=[], help="narrowing read principal (repeatable)")
    p_v2_put.add_argument("--restrict-write", action="append", default=[], help="narrowing write principal (repeatable)")
    p_v2_put.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_set = sec_sub.add_parser("set", help="set or rotate a single variable in a secret group")
    p_v2_set.add_argument("path", nargs="?", default="", help="group path")
    p_v2_set.add_argument("var_name", nargs="?", default="", help="variable name")
    p_v2_set.add_argument("value_pos", nargs="?", default=None, help="variable value")
    p_v2_set.add_argument("--path", dest="path_flag", default="", help="group path")
    p_v2_set.add_argument("--var", dest="var_flag", default="", help="variable name")
    p_v2_set.add_argument("--value", default=None, help="variable value")
    p_v2_set.add_argument("--value-file", default="", help="read value from file (or '-' for stdin)")
    p_v2_set.add_argument("--stdin", action="store_true", help="read value from stdin")
    p_v2_set.add_argument("--value-stdin", action="store_true", help="read value from stdin")
    p_v2_set.add_argument("--raw", action="store_true", help="preserve trailing newline")
    p_v2_set.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_del = sec_sub.add_parser("delete", help="soft-delete (or --purge) a secret group")
    p_v2_del.add_argument("path", nargs="?", default="", help="group path")
    p_v2_del.add_argument("--path", dest="path_flag", default="", help="group path")
    p_v2_del.add_argument("--purge", action="store_true", help="permanently purge group and crypto-shred DEK")
    p_v2_del.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_res = sec_sub.add_parser("resolve", help="resolve variables for an authorized secret group")
    p_v2_res.add_argument("path", nargs="?", default="", help="group path")
    p_v2_res.add_argument("--path", dest="path_flag", default="", help="group path")
    p_v2_res.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_aud = sec_sub.add_parser("audit", help="read audit log for a secret group")
    p_v2_aud.add_argument("path", nargs="?", default="", help="group path")
    p_v2_aud.add_argument("--path", dest="path_flag", default="", help="group path")
    p_v2_aud.add_argument("--limit", type=int, default=100, help="maximum audit rows")
    p_v2_aud.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_pk = sec_sub.add_parser("public-key", help="fetch server X25519 sealing public key")
    p_pk.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")


def cmd_secrets(
    args: argparse.Namespace, stdin: TextIO, stdout: TextIO, stderr: TextIO
) -> None:
    sub = getattr(args, "secrets_command", None)
    if sub == "slots":
        cmd_secrets_v2_slots(args, stdout)
    elif sub == "list":
        cmd_secrets_v2_list(args, stdout)
    elif sub == "get":
        cmd_secrets_v2_get(args, stdout)
    elif sub == "put":
        cmd_secrets_v2_put(args, stdout)
    elif sub == "set":
        cmd_secrets_v2_set(args, stdin, stdout)
    elif sub == "delete":
        cmd_secrets_v2_delete(args, stdout)
    elif sub == "resolve":
        cmd_secrets_v2_resolve(args, stdout)
    elif sub == "audit":
        cmd_secrets_v2_audit(args, stdout)
    elif sub == "public-key":
        cmd_secrets_public_key(args, stdout)
    else:
        raise CLIError(
            "expected secrets subcommand: slots, list, get, put, set, delete, resolve, audit, public-key"
        )
