"""Decoupled SecretGroups CLI subcommands and validation helpers (mirrors cmd/cli/secrets.go + secret_groups.go)."""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Optional, TextIO

from .auth import load_active_token
from .errors import CLIError, clean_base_url, default_server_url, quote_path_segment
from .http_client import check_success, http_request

MAX_SECRET_VALUE_BYTES = 1 << 20  # 1 MiB

_ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")
_GROUP_OR_ENTRY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
_SLOT_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")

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
        return f"slot name {name!r} must match ^[a-z][a-z0-9_-]{{0,63}}$"
    return None


def validate_entry_key(key: str) -> Optional[str]:
    if not key:
        return "entry key must not be empty"
    if len(key) > 128:
        return f"entry key {key!r} exceeds 128 characters"
    if ".." in key or not _GROUP_OR_ENTRY_RE.match(key):
        return f"entry key {key!r} must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{{0,127}}$"
    return None


def validate_group_name(name: str) -> Optional[str]:
    if not name:
        return "group name must not be empty"
    if len(name) > 128:
        return f"group name {name!r} exceeds 128 characters"
    if ".." in name or not _GROUP_OR_ENTRY_RE.match(name):
        return f"group name {name!r} must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{{0,127}}$"
    return None


def validate_owner_type(owner_type: str) -> Optional[str]:
    if owner_type not in ("org", "user", "service"):
        return f"invalid owner_type {owner_type!r} (allowed: org, user, service)"
    return None


def is_blocked_env_key(key: str) -> bool:
    k = (key or "").strip().upper()
    if not k:
        return True
    if k in _BLOCKED_ENV_KEYS:
        return True
    return any(k.startswith(pref) for pref in _BLOCKED_ENV_PREFIXES)


def _parse_bool_arg(raw: str) -> bool:
    low = raw.strip().lower()
    if low in ("1", "true", "t", "yes", "y"):
        return True
    if low in ("0", "false", "f", "no", "n"):
        return False
    raise argparse.ArgumentTypeError(f"invalid boolean value {raw!r} (expected true or false)")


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


def cmd_secrets_plugin_env(args: argparse.Namespace, stdout: TextIO) -> None:
    ns_id = (args.namespace or "").strip()
    if not ns_id:
        raise CLIError("--namespace is required")
    endpoint = f"{clean_base_url(args.server)}/v1/namespaces/{quote_path_segment(ns_id)}/plugin-env"
    token, active_file = load_active_token()
    status, status_text, body = http_request("GET", endpoint, token=token)
    ok = check_success(status, status_text, body, active_file)
    _pretty_print_json(ok, stdout)


def cmd_secrets_public_key(args: argparse.Namespace, stdout: TextIO) -> None:
    endpoint = f"{clean_base_url(args.server)}/v1/secrets/public-key"
    token, active_file = load_active_token()
    status, status_text, body = http_request("GET", endpoint, token=token)
    ok = check_success(status, status_text, body, active_file)
    _pretty_print_json(ok, stdout)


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


def _split_csv(raw: str) -> list[str]:
    return [part.strip() for part in (raw or "").split(",") if part.strip()]


def cmd_secrets_group(args: argparse.Namespace, stdout: TextIO) -> None:
    sub = getattr(args, "group_command", None)
    base = clean_base_url(args.server)
    if sub == "create":
        ot = (args.owner_type or "").strip()
        ot_err = validate_owner_type(ot)
        if ot_err:
            raise CLIError(ot_err)
        gn = (args.name or "").strip()
        gn_err = validate_group_name(gn)
        if gn_err:
            raise CLIError(gn_err)
        payload: Dict[str, Any] = {
            "owner_type": ot,
            "owner_id": (args.owner_id or "").strip(),
            "name": gn,
            "description": (args.description or "").strip(),
        }
        if args.metadata:
            try:
                obj = json.loads(args.metadata)
            except json.JSONDecodeError as exc:
                raise CLIError(f"invalid --metadata JSON object: {exc}") from exc
            if not isinstance(obj, dict):
                raise CLIError("--metadata must be a JSON object")
            payload["metadata"] = obj
        _json_request("POST", f"{base}/v1/secret-groups", payload, stdout)
    elif sub == "list":
        q: Dict[str, str] = {}
        if args.owner_type:
            ot_err = validate_owner_type(args.owner_type.strip())
            if ot_err:
                raise CLIError(ot_err)
            q["owner_type"] = args.owner_type.strip()
        if args.owner_id:
            q["owner_id"] = args.owner_id.strip()
        if args.include_deleted:
            q["include_deleted"] = "true"
        ep = f"{base}/v1/secret-groups"
        if q:
            ep += "?" + urllib.parse.urlencode(q)
        _json_request("GET", ep, None, stdout)
    elif sub == "get":
        gid = (args.group or "").strip()
        if not gid:
            raise CLIError("--group is required")
        ep = f"{base}/v1/secret-groups/{quote_path_segment(gid)}"
        if args.include_deleted:
            ep += "?include_deleted=true"
        _json_request("GET", ep, None, stdout)
    elif sub == "delete":
        gid = (args.group or "").strip()
        if not gid:
            raise CLIError("--group is required")
        ep = f"{base}/v1/secret-groups/{quote_path_segment(gid)}"
        if args.purge:
            ep += "?purge=true"
        _json_request("DELETE", ep, None, stdout)
    elif sub == "undelete":
        gid = (args.group or "").strip()
        if not gid:
            raise CLIError("--group is required")
        _json_request("POST", f"{base}/v1/secret-groups/{quote_path_segment(gid)}/undelete", None, stdout)
    elif sub == "audit":
        gid = (args.group or "").strip()
        if not gid:
            raise CLIError("--group is required")
        _json_request(
            "GET",
            f"{base}/v1/secret-groups/{quote_path_segment(gid)}/audit?limit={int(args.limit)}",
            None,
            stdout,
        )
    else:
        raise CLIError("expected secrets group subcommand: create, list, get, delete, undelete, audit")


def _read_secret_value(args: argparse.Namespace, stdin: TextIO, label: str) -> bytes:
    has_val = args.value is not None
    has_file = bool((args.value_file or "").strip())
    has_stdin = bool(args.value_stdin)
    sources = int(has_val) + int(has_file) + int(has_stdin)

    ct = (args.content_type or "text/plain").strip() or "text/plain"
    is_binary = bool(args.base64) or ct == "application/octet-stream"

    if sources > 1:
        raise CLIError(
            "specify at most one value source: --value-stdin, --value-file <path>, or --value <str>"
        )
    if sources == 0:
        if hasattr(stdin, "isatty") and stdin.isatty() and stdin is sys.stdin:
            entered = getpass.getpass(f"Secret value for {label}: ")
            raw_val = entered.encode("utf-8")
        else:
            raise CLIError(
                "specify a value source: --value-stdin, --value-file <path>, or --value <str>"
            )
    elif has_val:
        raw_val = str(args.value).encode("utf-8")
    elif has_stdin or (args.value_file or "").strip() == "-":
        raw_text = stdin.read()
        raw_val = raw_text.encode("utf-8") if isinstance(raw_text, str) else bytes(raw_text)
        if not args.raw and not is_binary:
            raw_val = _trim_single_trailing_newline(raw_val)
    else:
        try:
            raw_val = Path(args.value_file.strip()).read_bytes()
        except OSError as exc:
            raise CLIError(f"reading --value-file: {exc}") from exc
        if not args.raw and not is_binary:
            raw_val = _trim_single_trailing_newline(raw_val)

    if len(raw_val) > MAX_SECRET_VALUE_BYTES:
        raise CLIError(f"secret payload exceeds {MAX_SECRET_VALUE_BYTES}-byte limit")
    return raw_val


def cmd_secrets_entry(args: argparse.Namespace, stdin: TextIO, stdout: TextIO, stderr: TextIO) -> None:
    sub = getattr(args, "entry_command", None)
    base = clean_base_url(args.server)
    gid = (getattr(args, "group", "") or "").strip()
    if not gid:
        raise CLIError("--group is required")

    if sub == "list":
        q: Dict[str, str] = {}
        if args.include_deleted:
            q["include_deleted"] = "true"
        if args.include_expired:
            q["include_expired"] = "true"
        ep = f"{base}/v1/secret-groups/{quote_path_segment(gid)}/entries"
        if q:
            ep += "?" + urllib.parse.urlencode(q)
        _json_request("GET", ep, None, stdout)
        return

    kn = (getattr(args, "key", "") or "").strip()
    k_err = validate_entry_key(kn)
    if k_err:
        raise CLIError(k_err)

    if sub == "get":
        ep = f"{base}/v1/secret-groups/{quote_path_segment(gid)}/entries/{quote_path_segment(kn)}"
        if args.include_deleted:
            ep += "?include_deleted=true"
        _json_request("GET", ep, None, stdout)
    elif sub == "set":
        raw_val = _read_secret_value(args, stdin, kn)
        ct = (args.content_type or "text/plain").strip() or "text/plain"
        is_binary = bool(args.base64) or ct == "application/octet-stream"
        write_only = False if getattr(args, "readable", False) else bool(args.write_only)
        payload: Dict[str, Any] = {
            "content_type": ct,
            "write_only": write_only,
            "max_versions": int(args.max_versions),
        }
        if args.metadata:
            try:
                obj = json.loads(args.metadata)
            except json.JSONDecodeError as exc:
                raise CLIError(f"invalid --metadata JSON object: {exc}") from exc
            if not isinstance(obj, dict):
                raise CLIError("--metadata must be a JSON object")
            payload["metadata"] = obj
        if args.expires_at:
            payload["expires_at"] = args.expires_at.strip()
        if is_binary:
            payload["value_base64"] = base64.b64encode(raw_val).decode("ascii")
        else:
            payload["value"] = raw_val.decode("utf-8")
        ep = f"{base}/v1/secret-groups/{quote_path_segment(gid)}/entries/{quote_path_segment(kn)}"
        _json_request("PUT", ep, payload, stdout)
    elif sub == "delete":
        ep = f"{base}/v1/secret-groups/{quote_path_segment(gid)}/entries/{quote_path_segment(kn)}"
        if args.purge:
            ep += "?purge=true"
        _json_request("DELETE", ep, None, stdout)
    elif sub == "undelete":
        ep = f"{base}/v1/secret-groups/{quote_path_segment(gid)}/entries/{quote_path_segment(kn)}/undelete"
        _json_request("POST", ep, None, stdout)
    elif sub == "versions":
        ep = f"{base}/v1/secret-groups/{quote_path_segment(gid)}/entries/{quote_path_segment(kn)}/versions"
        _json_request("GET", ep, None, stdout)
    elif sub == "rollback":
        if int(args.version) <= 0:
            raise CLIError("--version must be a positive integer")
        ep = f"{base}/v1/secret-groups/{quote_path_segment(gid)}/entries/{quote_path_segment(kn)}/rollback"
        _json_request("POST", ep, {"version": int(args.version)}, stdout)
    else:
        raise CLIError("expected secrets entry subcommand: list, get, set, delete, undelete, versions, rollback")


def cmd_secrets_grant(args: argparse.Namespace, stdout: TextIO) -> None:
    sub = getattr(args, "grant_command", None)
    base = clean_base_url(args.server)
    if sub == "create":
        gid = (args.group or "").strip()
        ns_id = (args.namespace or "").strip()
        plugin = (args.plugin or "").strip()
        slot = (args.slot or "").strip()
        if not gid or not ns_id or not plugin or not slot:
            raise CLIError("--group, --namespace, --plugin, and --slot are required")
        slot_err = validate_slot_name(slot)
        if slot_err:
            raise CLIError(slot_err)
        payload: Dict[str, Any] = {
            "namespace_id": ns_id,
            "connect_node_type": (getattr(args, "connect_node", "") or "").strip(),
            "plugin_name": plugin,
            "slot_name": slot,
            "review_mode": (args.review_mode or "manual").strip(),
            "usage_promise": (args.usage_promise or "").strip(),
            "approved_code_hash": (args.approved_code_hash or "").strip(),
        }
        callers = _split_csv(args.allowed_callers)
        if callers:
            payload["allowed_callers"] = callers
        signers = _split_csv(getattr(args, "allowed_signers", "") or "")
        if signers:
            payload["allowed_signers"] = signers
        if args.key_map:
            try:
                km = json.loads(args.key_map)
            except json.JSONDecodeError as exc:
                raise CLIError(f"invalid --key-map JSON object: {exc}") from exc
            if not isinstance(km, dict):
                raise CLIError("--key-map must be a JSON object")
            payload["key_map"] = km
        _json_request("POST", f"{base}/v1/secret-groups/{quote_path_segment(gid)}/grants", payload, stdout)
    elif sub == "list":
        gid = (args.group or "").strip()
        ns_id = (args.namespace or "").strip()
        if bool(gid) == bool(ns_id):
            raise CLIError("specify exactly one of --group or --namespace")
        if gid:
            ep = f"{base}/v1/secret-groups/{quote_path_segment(gid)}/grants"
        else:
            ep = f"{base}/v1/namespaces/{quote_path_segment(ns_id)}/secret-grants"
        _json_request("GET", ep, None, stdout)
    elif sub == "update":
        grant_id = (args.grant or "").strip()
        if not grant_id:
            raise CLIError("--grant is required")
        payload = {}
        if args.status is not None:
            payload["status"] = args.status.strip()
        if getattr(args, "connect_node", None) is not None:
            payload["connect_node_type"] = args.connect_node.strip()
        if args.allowed_callers is not None:
            payload["allowed_callers"] = _split_csv(args.allowed_callers)
        if getattr(args, "allowed_signers", None) is not None:
            payload["allowed_signers"] = _split_csv(args.allowed_signers)
        if args.key_map is not None:
            try:
                km = json.loads(args.key_map)
            except json.JSONDecodeError as exc:
                raise CLIError(f"invalid --key-map JSON object: {exc}") from exc
            if not isinstance(km, dict):
                raise CLIError("--key-map must be a JSON object")
            payload["key_map"] = km
        if args.usage_promise is not None:
            payload["usage_promise"] = args.usage_promise.strip()
        if args.approved_code_hash is not None:
            payload["approved_code_hash"] = args.approved_code_hash.strip()
        if args.review_mode is not None:
            payload["review_mode"] = args.review_mode.strip()
        if not payload:
            raise CLIError("specify at least one field to update")
        _json_request("PATCH", f"{base}/v1/secret-grants/{quote_path_segment(grant_id)}", payload, stdout)
    elif sub == "revoke":
        grant_id = (args.grant or "").strip()
        if not grant_id:
            raise CLIError("--grant is required")
        _json_request("DELETE", f"{base}/v1/secret-grants/{quote_path_segment(grant_id)}", None, stdout)
    else:
        raise CLIError("expected secrets grant subcommand: create, list, update, revoke")


def _escape_path_segments(raw: str) -> str:
    parts = [p for p in (raw or "").strip().strip("/").split("/") if p]
    return "/".join(quote_path_segment(p) for p in parts)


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
        base64=False,
        content_type="text/plain",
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
        help="manage TRX secrets (v2: slots, list, get, put, set, delete, resolve, audit; legacy: group, entry, grant, plugin-env, public-key)",
    )
    sec_sub = p_sec.add_subparsers(dest="secrets_command")

    # --- V2 slot-first commands ---
    p_v2_slots = sec_sub.add_parser("slots", help="list active v2 secret slots for this deployment")
    p_v2_slots.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_list = sec_sub.add_parser("list", help="list secret groups under a v2 slot path")
    p_v2_list.add_argument("path", nargs="?", default="", help="slot path (e.g. org/andorean/login_idp)")
    p_v2_list.add_argument("--path", dest="path_flag", default="", help="slot path")
    p_v2_list.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_get = sec_sub.add_parser("get", help="get metadata for a v2 secret group")
    p_v2_get.add_argument("path", nargs="?", default="", help="group path (e.g. org/andorean/login_idp/microsoft_teams)")
    p_v2_get.add_argument("--path", dest="path_flag", default="", help="group path")
    p_v2_get.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_put = sec_sub.add_parser("put", help="create or update a v2 secret group and variables")
    p_v2_put.add_argument("path", nargs="?", default="", help="group path")
    p_v2_put.add_argument("--path", dest="path_flag", default="", help="group path")
    p_v2_put.add_argument("--description", default="", help="optional group description")
    p_v2_put.add_argument("--var", action="append", default=[], help="variable assignment KEY=VALUE (repeatable)")
    p_v2_put.add_argument("--restrict-read", action="append", default=[], help="narrowing read principal (repeatable)")
    p_v2_put.add_argument("--restrict-write", action="append", default=[], help="narrowing write principal (repeatable)")
    p_v2_put.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_set = sec_sub.add_parser("set", help="set or rotate a single variable in a v2 secret group")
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

    p_v2_del = sec_sub.add_parser("delete", help="soft-delete (or --purge) a v2 secret group")
    p_v2_del.add_argument("path", nargs="?", default="", help="group path")
    p_v2_del.add_argument("--path", dest="path_flag", default="", help="group path")
    p_v2_del.add_argument("--purge", action="store_true", help="permanently purge group and crypto-shred DEK")
    p_v2_del.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_res = sec_sub.add_parser("resolve", help="resolve variables for an authorized v2 secret group")
    p_v2_res.add_argument("path", nargs="?", default="", help="group path")
    p_v2_res.add_argument("--path", dest="path_flag", default="", help="group path")
    p_v2_res.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_v2_aud = sec_sub.add_parser("audit", help="read audit log for a v2 secret group")
    p_v2_aud.add_argument("path", nargs="?", default="", help="group path")
    p_v2_aud.add_argument("--path", dest="path_flag", default="", help="group path")
    p_v2_aud.add_argument("--limit", type=int, default=100, help="maximum audit rows")
    p_v2_aud.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    # --- group ---
    p_grp = sec_sub.add_parser("group", help="manage global namespace-independent secret groups")
    grp_sub = p_grp.add_subparsers(dest="group_command")
    p_gc = grp_sub.add_parser("create", help="create a global secret group")
    p_gc.add_argument("--owner-type", default="org", help="owner type: org, user, or service")
    p_gc.add_argument("--owner-id", default="", help="owner ID (defaults to current user for --owner-type=user)")
    p_gc.add_argument("--name", default="", help="group name (required)")
    p_gc.add_argument("--description", default="", help="optional description")
    p_gc.add_argument("--metadata", default="", help="optional non-secret JSON metadata object")
    p_gc.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_gl = grp_sub.add_parser("list", help="list accessible secret groups")
    p_gl.add_argument("--owner-type", default="", help="optional owner_type filter")
    p_gl.add_argument("--owner-id", default="", help="optional owner_id filter")
    p_gl.add_argument("--include-deleted", action="store_true", help="include soft-deleted groups")
    p_gl.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_gg = grp_sub.add_parser("get", help="get a secret group with entries and grants")
    p_gg.add_argument("--group", default="", help="group ID (required)")
    p_gg.add_argument("--include-deleted", action="store_true", help="include soft-deleted group/entries")
    p_gg.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_gd = grp_sub.add_parser("delete", help="soft-delete (or --purge + crypto-shred) a secret group")
    p_gd.add_argument("--group", default="", help="group ID (required)")
    p_gd.add_argument("--purge", action="store_true", help="permanently purge group and revoke DEK")
    p_gd.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_gu = grp_sub.add_parser("undelete", help="restore a soft-deleted secret group")
    p_gu.add_argument("--group", default="", help="group ID (required)")
    p_gu.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_ga = grp_sub.add_parser("audit", help="read audit log for a secret group")
    p_ga.add_argument("--group", default="", help="group ID (required)")
    p_ga.add_argument("--limit", type=int, default=50, help="maximum audit rows")
    p_ga.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    # --- entry ---
    p_ent = sec_sub.add_parser("entry", help="manage versioned encrypted entries inside a secret group")
    ent_sub = p_ent.add_subparsers(dest="entry_command")
    p_el = ent_sub.add_parser("list", help="list entries in a secret group")
    p_el.add_argument("--group", default="", help="group ID (required)")
    p_el.add_argument("--include-deleted", action="store_true", help="include soft-deleted entries")
    p_el.add_argument("--include-expired", action="store_true", help="include expired entries")
    p_el.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_eg = ent_sub.add_parser("get", help="get a single entry's metadata (or value if write_only=false)")
    p_eg.add_argument("--group", default="", help="group ID (required)")
    p_eg.add_argument("--key", default="", help="entry key name (required)")
    p_eg.add_argument("--include-deleted", action="store_true", help="include soft-deleted entry")
    p_eg.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_es = ent_sub.add_parser("set", help="create or rotate a versioned entry inside a secret group")
    p_es.add_argument("--group", default="", help="group ID (required)")
    p_es.add_argument("--key", default="", help="entry key name (required)")
    p_es.add_argument("--value", default=None, help="secret value string (prefer --value-stdin or --value-file)")
    p_es.add_argument("--value-file", default="", help="read value from file (or '-' for stdin)")
    p_es.add_argument("--value-stdin", action="store_true", help="read value from stdin")
    p_es.add_argument("--raw", action="store_true", help="preserve trailing newline")
    p_es.add_argument("--base64", action="store_true", help="upload encoded as value_base64")
    p_es.add_argument("--content-type", default="text/plain", help="content type")
    p_es.add_argument("--write-only", type=_parse_bool_arg, nargs="?", const=True, default=True, help="write-only (default: true)")
    p_es.add_argument("--readable", action="store_true", help="shorthand for --write-only=false")
    p_es.add_argument("--max-versions", type=int, default=10, help="maximum retained versions (default: 10)")
    p_es.add_argument("--metadata", default="", help="optional non-secret JSON metadata object")
    p_es.add_argument("--expires-at", default="", help="optional RFC3339 expiration timestamp")
    p_es.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_ed = ent_sub.add_parser("delete", help="soft-delete (or --purge) an entry")
    p_ed.add_argument("--group", default="", help="group ID (required)")
    p_ed.add_argument("--key", default="", help="entry key name (required)")
    p_ed.add_argument("--purge", action="store_true", help="permanently purge entry and versions")
    p_ed.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_eu = ent_sub.add_parser("undelete", help="restore a soft-deleted entry")
    p_eu.add_argument("--group", default="", help="group ID (required)")
    p_eu.add_argument("--key", default="", help="entry key name (required)")
    p_eu.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_ev = ent_sub.add_parser("versions", help="list retained versions of an entry")
    p_ev.add_argument("--group", default="", help="group ID (required)")
    p_ev.add_argument("--key", default="", help="entry key name (required)")
    p_ev.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_er = ent_sub.add_parser("rollback", help="roll back an entry to a prior version")
    p_er.add_argument("--group", default="", help="group ID (required)")
    p_er.add_argument("--key", default="", help="entry key name (required)")
    p_er.add_argument("--version", type=int, default=0, help="target version number (required)")
    p_er.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    # --- grant ---
    p_grt = sec_sub.add_parser("grant", help="manage two-part access grants from groups to namespace plugin slots")
    grt_sub = p_grt.add_subparsers(dest="grant_command")
    p_grc = grt_sub.add_parser("create", help="create/approve a grant to a namespace plugin slot")
    p_grc.add_argument("--group", default="", help="group ID (required)")
    p_grc.add_argument("--namespace", default="", help="target namespace ID (required)")
    p_grc.add_argument("--connect-node", default="", help="optional ConnectNode type restriction")
    p_grc.add_argument("--plugin", default="", help="target plugin name (required)")
    p_grc.add_argument("--slot", default="", help="target plugin secret_slot name (required)")
    p_grc.add_argument("--allowed-callers", default="", help="comma-separated allowed callers (e.g. '*' or 'user:alice@andorean.com,svc/sa__app')")
    p_grc.add_argument("--allowed-signers", default="", help="optional comma-separated required deploy signers (e.g. 'svc/release-manager-prod' or '$owner')")
    p_grc.add_argument("--key-map", default="", help="optional JSON map of {ENV_KEY: group_key}")
    p_grc.add_argument("--usage-promise", default="", help="optional usage promise for audit/code-review agent")
    p_grc.add_argument("--approved-code-hash", default="", help="optional approved plugin code SHA-256 hash")
    p_grc.add_argument("--review-mode", default="manual", help="review mode: manual or auto_agent")
    p_grc.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_grl = grt_sub.add_parser("list", help="list grants by --group or --namespace")
    p_grl.add_argument("--group", default="", help="group ID")
    p_grl.add_argument("--namespace", default="", help="namespace ID")
    p_grl.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_gru = grt_sub.add_parser("update", help="update a grant's status, allowed callers, or review metadata")
    p_gru.add_argument("--grant", default="", help="grant ID (required)")
    p_gru.add_argument("--status", default=None, help="new status: ACTIVE, PENDING_REVIEW, SUSPENDED, REVOKED")
    p_gru.add_argument("--connect-node", default=None, help="new ConnectNode type restriction")
    p_gru.add_argument("--allowed-callers", default=None, help="new comma-separated allowed callers")
    p_gru.add_argument("--allowed-signers", default=None, help="new comma-separated required deploy signers")
    p_gru.add_argument("--key-map", default=None, help="new JSON key map")
    p_gru.add_argument("--usage-promise", default=None, help="new usage promise")
    p_gru.add_argument("--approved-code-hash", default=None, help="new approved code hash")
    p_gru.add_argument("--review-mode", default=None, help="new review mode")
    p_gru.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_grr = grt_sub.add_parser("revoke", help="revoke and delete a grant")
    p_grr.add_argument("--grant", default="", help="grant ID (required)")
    p_grr.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

    p_pe = sec_sub.add_parser("plugin-env", help="inspect plugin.yaml secret_slots vs active grants and keys")
    p_pe.add_argument("--namespace", default="", help="namespace ID (required)")
    p_pe.add_argument("--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)")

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
    elif sub == "group":
        cmd_secrets_group(args, stdout)
    elif sub == "entry":
        cmd_secrets_entry(args, stdin, stdout, stderr)
    elif sub == "grant":
        cmd_secrets_grant(args, stdout)
    elif sub == "plugin-env":
        cmd_secrets_plugin_env(args, stdout)
    elif sub == "public-key":
        cmd_secrets_public_key(args, stdout)
    else:
        raise CLIError(
            "expected secrets subcommand: slots, list, get, put, set, delete, resolve, audit, group, entry, grant, plugin-env, public-key"
        )
