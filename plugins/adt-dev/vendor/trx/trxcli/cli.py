"""Argument parsing, subcommand handlers, and main entrypoint (mirrors cmd/cli/main.go)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
from pathlib import Path
from typing import List, TextIO

from .auth import cmd_login, cmd_logout, cmd_whoami, load_active_token
from .bundle import parse_namespace_dir, validate_bundle
from .connector_ws import cmd_connect, default_proxy_url
from .errors import (
    CLIError,
    DEFAULT_CLIENT_ID,
    DEFAULT_ISSUER_URL,
    DEFAULT_LOGIN_SCOPES,
    VERSION,
    clean_base_url,
    default_server_url,
    default_worker_url,
    env_first,
    parse_acl_entries,
    parse_duration_seconds,
    quote_path_segment,
)
from .http_client import check_success, http_request
from .secrets_cmd import cmd_secrets, register_secrets_subparser


def cmd_validate(args: argparse.Namespace, stdout: TextIO) -> None:
    if not args.dir.strip():
        raise CLIError("--dir is required")
    bundle = parse_namespace_dir(args.dir)
    ns_id = str((bundle.get("config") or {}).get("namespace_id") or "").strip()
    if not ns_id:
        raise CLIError("namespace.yaml is missing namespace_id")
    errs = validate_bundle(bundle)
    if errs:
        joined = "\n  - ".join(errs)
        raise CLIError(f"invalid namespace bundle:\n  - {joined}")
    print(
        f'valid namespace "{ns_id}" (state_nodes={len(bundle["state_nodes"])}, '
        f'input_nodes={len(bundle["input_nodes"])}, '
        f'connect_nodes={len(bundle["connect_nodes"])}, '
        f'events={len(bundle["event_types"])})',
        file=stdout,
    )


def cmd_deploy(args: argparse.Namespace, stdout: TextIO) -> None:
    if not args.dir.strip():
        raise CLIError("--dir is required")
    bundle = parse_namespace_dir(args.dir)
    config = bundle.setdefault("config", {})
    override_ns = (getattr(args, "namespace_id", "") or "").strip()
    if override_ns:
        config["namespace_id"] = override_ns

    acls = config.get("acls")
    if not isinstance(acls, dict):
        acls = {}
    read_entries = parse_acl_entries(getattr(args, "acl_read", "") or "")
    write_entries = parse_acl_entries(getattr(args, "acl_write", "") or "")
    admin_entries = parse_acl_entries(getattr(args, "acl_admin", "") or "")
    if read_entries:
        acls["read_roles"] = read_entries
    if write_entries:
        acls["write_roles"] = write_entries
    if admin_entries:
        acls["admin_roles"] = admin_entries
    if read_entries or write_entries or admin_entries:
        config["acls"] = acls

    ns_id = str(config.get("namespace_id") or "").strip()
    if not ns_id:
        raise CLIError("namespace.yaml is missing namespace_id")
    errs = validate_bundle(bundle)
    if errs:
        joined = "\n  - ".join(errs)
        raise CLIError(f"invalid namespace bundle:\n  - {joined}")

    token, active_file = load_active_token()
    endpoint = f"{clean_base_url(args.server)}/v1/namespaces"
    payload = json.dumps(bundle).encode("utf-8")
    status, status_text, body = http_request(
        "POST",
        endpoint,
        body=payload,
        headers={"Content-Type": "application/json"},
        token=token,
    )
    ok = check_success(status, status_text, body, active_file)
    print(ok.decode("utf-8", errors="replace").strip(), file=stdout)


def cmd_list_namespaces(args: argparse.Namespace, stdout: TextIO) -> None:
    token, active_file = load_active_token()
    endpoint = f"{clean_base_url(args.server)}/v1/namespaces"
    status, status_text, body = http_request("GET", endpoint, token=token)
    ok = check_success(status, status_text, body, active_file)
    text = ok.decode("utf-8", errors="replace").strip()
    try:
        raw_list = json.loads(text)
    except json.JSONDecodeError:
        print(text, file=stdout)
        return
    if not isinstance(raw_list, list):
        print(text, file=stdout)
        return
    summaries = [
        {
            "namespace_id": ns.get("namespace_id", ""),
            "version": ns.get("version", 0),
            "update_time": ns.get("update_time", ""),
        }
        for ns in raw_list
        if isinstance(ns, dict)
    ]
    print(json.dumps(summaries, indent=2), file=stdout)


def cmd_send_event(args: argparse.Namespace, stdout: TextIO) -> None:
    if not args.namespace or not args.event_type:
        raise CLIError("--namespace and --event-type are required")
    try:
        payload_obj = json.loads(args.payload)
    except json.JSONDecodeError as exc:
        raise CLIError(f"invalid JSON --payload: {exc}") from exc

    token, active_file = load_active_token()
    ev = {
        "namespace_id": args.namespace,
        "event_type": args.event_type,
        "payload": payload_obj,
        "sender": "cli",
    }
    endpoint = f"{clean_base_url(args.worker)}/v1/events"
    status, status_text, body = http_request(
        "POST",
        endpoint,
        body=json.dumps(ev).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        token=token,
    )
    ok = check_success(status, status_text, body, active_file)
    print(ok.decode("utf-8", errors="replace").strip(), file=stdout)


def cmd_get_instance(args: argparse.Namespace, stdout: TextIO) -> None:
    token, active_file = load_active_token()
    endpoint = (
        f"{clean_base_url(args.worker)}/v1/state/"
        f"{quote_path_segment(args.namespace)}/"
        f"{quote_path_segment(args.type)}/"
        f"{quote_path_segment(args.id)}"
    )
    status, status_text, body = http_request("GET", endpoint, token=token)
    ok = check_success(status, status_text, body, active_file)
    print(ok.decode("utf-8", errors="replace").strip(), file=stdout)


def cmd_list_instances(args: argparse.Namespace, stdout: TextIO) -> None:
    token, active_file = load_active_token()
    endpoint = (
        f"{clean_base_url(args.worker)}/v1/instances/"
        f"{quote_path_segment(args.namespace)}/"
        f"{quote_path_segment(args.type)}"
    )
    status, status_text, body = http_request("GET", endpoint, token=token)
    ok = check_success(status, status_text, body, active_file)
    print(ok.decode("utf-8", errors="replace").strip(), file=stdout)


def cmd_get_history(args: argparse.Namespace, stdout: TextIO) -> None:
    token, active_file = load_active_token()
    endpoint = (
        f"{clean_base_url(args.worker)}/v1/history/"
        f"{quote_path_segment(args.namespace)}/"
        f"{quote_path_segment(args.type)}/"
        f"{quote_path_segment(args.id)}/"
        f"{quote_path_segment(args.component)}"
    )
    status, status_text, body = http_request("GET", endpoint, token=token)
    ok = check_success(status, status_text, body, active_file)
    print(ok.decode("utf-8", errors="replace").strip(), file=stdout)


def cmd_query_index(args: argparse.Namespace, stdout: TextIO) -> None:
    token, active_file = load_active_token()
    q = urllib.parse.urlencode(
        {
            "namespace_id": args.namespace,
            "index_name": args.index,
            "index_value": args.value,
        }
    )
    endpoint = f"{clean_base_url(args.worker)}/v1/index?{q}"
    status, status_text, body = http_request("GET", endpoint, token=token)
    ok = check_success(status, status_text, body, active_file)
    print(ok.decode("utf-8", errors="replace").strip(), file=stdout)


def cmd_delete(args: argparse.Namespace, stdout: TextIO) -> None:
    if not args.namespace.strip():
        raise CLIError("--namespace is required")
    token, active_file = load_active_token()
    endpoint = f"{clean_base_url(args.server)}/v1/namespaces/{quote_path_segment(args.namespace)}"
    status, status_text, body = http_request("DELETE", endpoint, token=token)
    check_success(status, status_text, body, active_file)
    print(f"Status: {status_text}", file=stdout)


def cmd_clone(args: argparse.Namespace, stdout: TextIO) -> None:
    if not args.namespace.strip():
        raise CLIError("--namespace is required")
    token, active_file = load_active_token()
    endpoint = f"{clean_base_url(args.server)}/v1/namespaces/{quote_path_segment(args.namespace)}"
    status, status_text, body = http_request("GET", endpoint, token=token)
    ok = check_success(status, status_text, body, active_file)
    try:
        ns_obj = json.loads(ok.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise CLIError(f"failed to decode response: {exc}") from exc

    bundle_json = ns_obj.get("bundle_json")
    if isinstance(bundle_json, (dict, list)):
        out_bytes = json.dumps(bundle_json, indent=2).encode("utf-8")
    elif isinstance(bundle_json, str):
        out_bytes = bundle_json.encode("utf-8")
    else:
        out_bytes = ok
    Path(args.output).write_bytes(out_bytes)
    print(f"Cloned bundle to {args.output}", file=stdout)


def cmd_daemons(args: argparse.Namespace, stdout: TextIO) -> None:
    if not args.namespace.strip():
        raise CLIError("--namespace is required")
    token, active_file = load_active_token()
    endpoint = f"{clean_base_url(args.worker)}/v1/daemons/{quote_path_segment(args.namespace)}"
    status, status_text, body = http_request("GET", endpoint, token=token)
    ok = check_success(status, status_text, body, active_file)
    print(ok.decode("utf-8", errors="replace"), file=stdout)


def cmd_restart_daemon(args: argparse.Namespace, stdout: TextIO) -> None:
    if not args.namespace.strip() or not args.connect_node.strip():
        raise CLIError("--namespace and --connect-node are required")
    token, active_file = load_active_token()
    endpoint = (
        f"{clean_base_url(args.worker)}/v1/daemons/"
        f"{quote_path_segment(args.namespace)}/{quote_path_segment(args.connect_node)}/restart"
    )
    payload = json.dumps({"slot_key": args.slot.strip()}).encode("utf-8")
    status, status_text, body = http_request("POST", endpoint, body=payload, token=token)
    ok = check_success(status, status_text, body, active_file)
    print(ok.decode("utf-8", errors="replace"), file=stdout)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 cmd/pycli",
        description="TRX2 command-line interface (zero-dependency Python 3 stdlib implementation)",
    )
    sub = parser.add_subparsers(dest="command")

    p_login = sub.add_parser("login", help="authenticate with Keycloak and store token")
    p_login.add_argument(
        "--server",
        default=os.environ.get("TRX_LOGIN_SERVER", ""),
        help="TRX/ADT server URL to auto-discover issuer, client_id, and /api/auth/token proxy (e.g. https://adt-staging.andorean.com)",
    )
    p_login.add_argument(
        "--token-proxy",
        default=os.environ.get("TRX_TOKEN_PROXY_URL", ""),
        help="OIDC JSON token proxy URL (e.g. https://adt-staging.andorean.com/api/auth/token)",
    )
    p_login.add_argument(
        "--issuer",
        default=env_first("TRX_AUTH_ISSUER_URL", "AUTH_ISSUER_URL", DEFAULT_ISSUER_URL),
        help="Keycloak OIDC issuer URL (env: TRX_AUTH_ISSUER_URL)",
    )
    p_login.add_argument(
        "--client-id",
        default=env_first("TRX_CLIENT_ID", DEFAULT_CLIENT_ID),
        help="Keycloak OIDC client ID (env: TRX_CLIENT_ID)",
    )
    p_login.add_argument(
        "--client-secret",
        default=os.environ.get("TRX_CLIENT_SECRET", ""),
        help="Keycloak client secret (env: TRX_CLIENT_SECRET)",
    )
    p_login.add_argument(
        "--flow",
        default="auto",
        help="auth flow: auto, browser, device, client-credentials, password",
    )
    p_login.add_argument("--scopes", default=DEFAULT_LOGIN_SCOPES, help="OIDC scopes")
    p_login.add_argument(
        "--token-file",
        default="",
        help="token destination path (default: $TRX_TOKEN_FILE or ~/.config/trx/token)",
    )
    p_login.add_argument(
        "--port",
        type=int,
        default=0,
        help="localhost callback port for browser PKCE flow (0 picks ephemeral port)",
    )
    p_login.add_argument(
        "--no-browser",
        action="store_true",
        help="print the login URL instead of launching a browser",
    )
    p_login.add_argument(
        "--username",
        default=os.environ.get("TRX_USERNAME", ""),
        help="username for password grant flow (env: TRX_USERNAME)",
    )
    p_login.add_argument(
        "--password-stdin",
        action="store_true",
        help="read password from stdin for password grant flow",
    )
    p_login.add_argument(
        "--timeout",
        type=parse_duration_seconds,
        default=180.0,
        help="login timeout (e.g. 3m, 30s, or 180)",
    )

    sub.add_parser("whoami", help="inspect active token claims (email, permissions, expiry)")

    p_logout = sub.add_parser("logout", help="remove stored token file")
    p_logout.add_argument(
        "--token-file",
        default="",
        help="token file to remove (default: $TRX_TOKEN_FILE or ~/.config/trx/token)",
    )

    p_val = sub.add_parser("validate", help="validate a namespace directory offline")
    p_val.add_argument("--dir", default="", help="namespace directory path (required)")

    p_dep = sub.add_parser("deploy", help="validate and deploy a namespace directory")
    p_dep.add_argument("--dir", default="", help="namespace directory path (required)")
    p_dep.add_argument(
        "--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)"
    )
    p_dep.add_argument(
        "--namespace-id",
        default="",
        help="override namespace_id from namespace.yaml (e.g. shared__<org_id>__<name>)",
    )
    p_dep.add_argument(
        "--acl-read",
        default="",
        help="override acls.read_roles (comma-separated perm/..., svc/..., user/...)",
    )
    p_dep.add_argument(
        "--acl-write",
        default="",
        help="override acls.write_roles (comma-separated perm/..., svc/..., user/...)",
    )
    p_dep.add_argument(
        "--acl-admin",
        default="",
        help="override acls.admin_roles (comma-separated perm/..., svc/..., user/...)",
    )

    p_ls = sub.add_parser("list-namespaces", help="list deployed namespaces")
    p_ls.add_argument(
        "--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)"
    )

    p_ev = sub.add_parser("send-event", help="send an input event to trx-worker")
    p_ev.add_argument("--namespace", default="", help="namespace ID (required)")
    p_ev.add_argument("--event-type", default="", help="input event type (required)")
    p_ev.add_argument("--payload", default="{}", help="JSON event payload")
    p_ev.add_argument(
        "--worker", default=default_worker_url(), help="trx-worker base URL (env: TRX_WORKER)"
    )

    p_gi = sub.add_parser("get-instance", help="fetch a state instance")
    p_gi.add_argument("--namespace", default="", help="namespace ID")
    p_gi.add_argument("--type", default="", help="state node type")
    p_gi.add_argument("--id", default="", help="instance ID")
    p_gi.add_argument(
        "--worker", default=default_worker_url(), help="trx-worker base URL (env: TRX_WORKER)"
    )

    p_li = sub.add_parser("list-instances", help="list state instances")
    p_li.add_argument("--namespace", default="", help="namespace ID")
    p_li.add_argument("--type", default="", help="state node type")
    p_li.add_argument(
        "--worker", default=default_worker_url(), help="trx-worker base URL (env: TRX_WORKER)"
    )

    p_gh = sub.add_parser("get-history", help="get component state history")
    p_gh.add_argument("--namespace", default="", help="namespace ID")
    p_gh.add_argument("--type", default="", help="state node type")
    p_gh.add_argument("--id", default="", help="instance ID")
    p_gh.add_argument("--component", default="", help="component ID")
    p_gh.add_argument(
        "--worker", default=default_worker_url(), help="trx-worker base URL (env: TRX_WORKER)"
    )

    p_qi = sub.add_parser("query-index", help="query a secondary index")
    p_qi.add_argument("--namespace", default="", help="namespace ID")
    p_qi.add_argument("--index", default="", help="index name")
    p_qi.add_argument("--value", default="", help="index value")
    p_qi.add_argument(
        "--worker", default=default_worker_url(), help="trx-worker base URL (env: TRX_WORKER)"
    )

    p_dm = sub.add_parser("daemons", help="list active bootstrapped resident daemon slots for a namespace")
    p_dm.add_argument("--namespace", default="", help="namespace ID (required)")
    p_dm.add_argument(
        "--worker", default=default_worker_url(), help="trx-worker base URL (env: TRX_WORKER)"
    )

    p_rd = sub.add_parser("restart-daemon", help="request graceful restart of a bootstrapped ConnectNode daemon")
    p_rd.add_argument("--namespace", default="", help="namespace ID (required)")
    p_rd.add_argument("--connect-node", default="", help="connect_node_type (required)")
    p_rd.add_argument("--slot", default="", help="optional slot_key (empty = all slots)")
    p_rd.add_argument(
        "--worker", default=default_worker_url(), help="trx-worker base URL (env: TRX_WORKER)"
    )

    p_del = sub.add_parser("delete", help="delete a deployed namespace")
    p_del.add_argument("--namespace", default="", help="namespace ID (required)")
    p_del.add_argument(
        "--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)"
    )

    p_cl = sub.add_parser("clone", help="download a deployed namespace bundle JSON")
    p_cl.add_argument("--namespace", default="", help="namespace ID (required)")
    p_cl.add_argument("--output", default="bundle.json", help="output JSON file path")
    p_cl.add_argument(
        "--server", default=default_server_url(), help="trx-server base URL (env: TRX_SERVER)"
    )

    p_conn = sub.add_parser(
        "connect", help="connect to trx-connector-proxy over WebSocket to execute local plugins/agent"
    )
    p_conn.add_argument(
        "--proxy",
        default=default_proxy_url(),
        help="trx-connector-proxy WebSocket URL (env: TRX_CONNECTOR_PROXY_URL, e.g. wss://.../trx/connect-proxy)",
    )
    p_conn.add_argument(
        "--namespace",
        default=os.environ.get("TRX_NAMESPACE_ID", "*"),
        help="namespace ID to serve (default: * for all namespaces)",
    )
    p_conn.add_argument(
        "--address",
        default=os.environ.get("TRX_CONNECTOR_ADDRESS", ""),
        help="connector registration address (defaults to JWT email claim)",
    )
    p_conn.add_argument(
        "--org",
        default=os.environ.get("ORG_ID", ""),
        help="optional organization ID metadata",
    )
    p_conn.add_argument(
        "--dir",
        default=".",
        help="namespace or plugins working directory (default: .)",
    )
    p_conn.add_argument(
        "--enable-claude",
        action="store_true",
        help="allow incoming Claude CLI (kind=2) tasks to execute locally",
    )
    p_conn.add_argument(
        "--claude-bin",
        default=os.environ.get("CLAUDE_BIN", "claude"),
        help="path to local claude CLI binary (when --enable-claude is set)",
    )

    register_secrets_subparser(sub)

    sub.add_parser("version", help="print CLI version")
    return parser


def run(
    argv: List[str],
    *,
    stdin: TextIO = sys.stdin,
    stdout: TextIO = sys.stdout,
    stderr: TextIO = sys.stderr,
) -> int:
    parser = build_parser()
    if not argv:
        print(
            "expected subcommand: login, whoami, logout, validate, deploy, list-namespaces, "
            "send-event, get-instance, list-instances, get-history, query-index, delete, clone, connect, secrets, version",
            file=stderr,
        )
        return 1
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1

    try:
        cmd = args.command
        if cmd == "version":
            print(VERSION, file=stdout)
        elif cmd == "login":
            cmd_login(args, stdin, stdout, stderr)
        elif cmd == "whoami":
            cmd_whoami(args, stdout)
        elif cmd == "logout":
            cmd_logout(args, stdout)
        elif cmd == "validate":
            cmd_validate(args, stdout)
        elif cmd == "deploy":
            cmd_deploy(args, stdout)
        elif cmd == "list-namespaces":
            cmd_list_namespaces(args, stdout)
        elif cmd == "send-event":
            cmd_send_event(args, stdout)
        elif cmd == "get-instance":
            cmd_get_instance(args, stdout)
        elif cmd == "list-instances":
            cmd_list_instances(args, stdout)
        elif cmd == "get-history":
            cmd_get_history(args, stdout)
        elif cmd == "query-index":
            cmd_query_index(args, stdout)
        elif cmd == "daemons":
            cmd_daemons(args, stdout)
        elif cmd == "restart-daemon":
            cmd_restart_daemon(args, stdout)
        elif cmd == "delete":
            cmd_delete(args, stdout)
        elif cmd == "clone":
            cmd_clone(args, stdout)
        elif cmd == "connect":
            cmd_connect(args, stdout, stderr)
        elif cmd == "secrets":
            cmd_secrets(args, stdin, stdout, stderr)
        else:
            raise CLIError(f"unknown subcommand {cmd}")
        return 0
    except CLIError as exc:
        print(str(exc), file=stderr)
        return 1


def main() -> None:
    sys.exit(run(sys.argv[1:]))
