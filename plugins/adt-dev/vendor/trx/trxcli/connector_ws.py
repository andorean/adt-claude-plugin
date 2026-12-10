"""Zero-dependency RFC 6455 WebSocket client & local TRX connector daemon.

Connects to trx-connector-proxy's WebSocket listener (e.g.
`wss://platinumland.andorean.com/trx/connect-proxy` or `ws://localhost:8003/connect`)
using the exact same JSON ConnectorFrame / ProxyFrame wire protocol as Go gRPC
and WebSocket connectors.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import posixpath
import re
import secrets
import shutil
import signal
import socket
import ssl
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, TextIO, Tuple

from .auth import decode_token_info, load_active_token
from .bundle import canonicalize_requirements, parse_and_validate_requirements
from .errors import CLIError, env_first
from .yaml_parser import load_yaml

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_WS_MAX_PAYLOAD = 16 * 1024 * 1024  # 16 MiB

_OP_CONTINUATION = 0x0
_OP_TEXT = 0x1
_OP_BINARY = 0x2
_OP_CLOSE = 0x8
_OP_PING = 0x9
_OP_PONG = 0xA

COMMAND_KIND_UNSPECIFIED = 0
COMMAND_KIND_PLUGIN = 1
COMMAND_KIND_CLAUDE = 2
COMMAND_KIND_DAEMON_START = 3
COMMAND_KIND_DAEMON_RPC = 4

ERROR_CODE_BUNDLE_NOT_CACHED = "BUNDLE_NOT_CACHED"
_DEFAULT_MAX_ACTIVE_DAEMON_PROCS = 16
_DEFAULT_DAEMON_GRACE_SEC = 15
_DEFAULT_DAEMON_LIVENESS_SEC = 60

_MAX_BUNDLE_FILES = 200
_MAX_BUNDLE_UNCOMPRESSED_BYTES = 16 * 1024 * 1024
_MAX_BUNDLE_COMPRESSED_BYTES = 4 * 1024 * 1024
_MAX_CACHED_VERSIONS = 5
_MAX_CACHED_VENVS = 20
_VENV_MAX_AGE_SEC = 7 * 24 * 3600
_VENV_INSTALL_TIMEOUT_SEC = 120
_DEFAULT_MAX_ACTIVE_PLUGIN_PROCS = 16

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_PLUGIN_BASE_ALLOWED_ENV_KEYS = {
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "TERM",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "ORG_ID",
    "POD_NAME",
    "PYTHONPATH",
}

_BLOCKED_PLUGIN_ENV_KEYS = {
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
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
}


def _is_blocked_plugin_env_key(key: str) -> bool:
    return key in _BLOCKED_PLUGIN_ENV_KEYS or key.startswith("CLAUDE_CODE_OAUTH_TOKEN_")


def build_plugin_env(
    base_env: Mapping[str, str],
    *,
    synced_cache_dir: Optional[Path] = None,
    tmp_dir: Optional[str] = None,
    extra_allowlist: Optional[List[str]] = None,
) -> Dict[str, str]:
    """Build a minimal, allowlist-based environment for plugin subprocesses.

    Scrubs all Claude, TRX, ADT, and cloud credential environment variables even
    if accidentally named in PLUGIN_ENV_ALLOWLIST, matching Go BuildPluginEnv.
    """
    if extra_allowlist is None:
        raw_extra = base_env.get("PLUGIN_ENV_ALLOWLIST", "")
        extra_allowlist = [p.strip() for p in raw_extra.split(",") if p.strip()]
    allowed_extra = {k for k in extra_allowlist if k and not _is_blocked_plugin_env_key(k)}

    out: Dict[str, str] = {}
    for key, val in base_env.items():
        if _is_blocked_plugin_env_key(key):
            continue
        if key in _PLUGIN_BASE_ALLOWED_ENV_KEYS or key.startswith("TRX_PLUGIN_") or key in allowed_extra:
            out[key] = val

    out["PYTHONDONTWRITEBYTECODE"] = "1"
    if tmp_dir:
        out["TMPDIR"] = tmp_dir
    if synced_cache_dir is not None:
        existing_pp = out.get("PYTHONPATH", "").strip()
        out["PYTHONPATH"] = (
            f"{synced_cache_dir}{os.pathsep}{existing_pp}"
            if existing_pp
            else str(synced_cache_dir)
        )
    return out


def _matches_allowed_pattern(value: str, patterns: List[str]) -> bool:
    for pat in patterns:
        if pat == "*":
            return True
        if not value:
            continue
        if pat.endswith("*"):
            if value.startswith(pat[:-1]):
                return True
        elif value == pat:
            return True
    return False


class BundleNotCachedError(CLIError):
    """Raised when a requested custom plugin bundle SHA-256 is not cached locally."""


def _ws_accept_key(ws_key: str) -> str:
    digest = hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _recv_exact(sock: socket.socket, n: int, buf: bytearray) -> bytes:
    while len(buf) < n:
        chunk = sock.recv(max(4096, n - len(buf)))
        if not chunk:
            raise EOFError("websocket connection closed")
        buf.extend(chunk)
    out = bytes(buf[:n])
    del buf[:n]
    return out


class WebSocketClient:
    """Minimal RFC 6455 client supporting ws:// and wss:// with stdlib only."""

    def __init__(self, sock: socket.socket, initial_buf: bytes = b"") -> None:
        self._sock = sock
        self._buf = bytearray(initial_buf)
        self._write_lock = threading.Lock()
        self._closed = False

    @classmethod
    def connect(
        cls,
        raw_url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = 15.0,
    ) -> "WebSocketClient":
        parsed = urllib.parse.urlparse(raw_url.strip())
        if parsed.scheme not in ("ws", "wss"):
            raise CLIError(f"unsupported WebSocket URL scheme {parsed.scheme!r} (expected ws:// or wss://)")
        if not parsed.hostname:
            raise CLIError(f"WebSocket URL missing host: {raw_url!r}")

        port = parsed.port or (443 if parsed.scheme == "wss" else 80)
        host_header = parsed.netloc
        req_path = parsed.path or "/"
        if parsed.query:
            req_path = f"{req_path}?{parsed.query}"

        raw_sock = socket.create_connection((parsed.hostname, port), timeout=timeout)
        sock: socket.socket = raw_sock
        try:
            if parsed.scheme == "wss":
                ctx = ssl.create_default_context()
                sock = ctx.wrap_socket(raw_sock, server_hostname=parsed.hostname)

            ws_key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
            req_lines = [
                f"GET {req_path} HTTP/1.1",
                f"Host: {host_header}",
                "Upgrade: websocket",
                "Connection: Upgrade",
                f"Sec-WebSocket-Key: {ws_key}",
                "Sec-WebSocket-Version: 13",
            ]
            for k, v in (headers or {}).items():
                if k.lower() in (
                    "host",
                    "upgrade",
                    "connection",
                    "sec-websocket-key",
                    "sec-websocket-version",
                ):
                    continue
                req_lines.append(f"{k}: {v}")
            req_bytes = ("\r\n".join(req_lines) + "\r\n\r\n").encode("utf-8")
            sock.sendall(req_bytes)

            resp_buf = bytearray()
            while b"\r\n\r\n" not in resp_buf:
                chunk = sock.recv(4096)
                if not chunk:
                    raise CLIError("WebSocket server closed connection during handshake")
                resp_buf.extend(chunk)
                if len(resp_buf) > 65536:
                    raise CLIError("WebSocket handshake response headers too large")

            sep = resp_buf.index(b"\r\n\r\n")
            head_raw = bytes(resp_buf[:sep]).decode("iso-8859-1")
            leftover = bytes(resp_buf[sep + 4 :])
            lines = head_raw.split("\r\n")
            status_line = lines[0] if lines else ""
            parts = status_line.split(" ", 2)
            status_code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
            resp_headers: Dict[str, str] = {}
            for ln in lines[1:]:
                if ":" in ln:
                    hk, hv = ln.split(":", 1)
                    resp_headers[hk.strip().lower()] = hv.strip()

            if status_code != 101:
                body_hint = leftover.decode("utf-8", errors="replace").strip()
                msg = f"WebSocket handshake failed ({status_line})"
                if body_hint:
                    msg = f"{msg}: {body_hint}"
                raise CLIError(msg)

            expected_accept = _ws_accept_key(ws_key)
            if resp_headers.get("sec-websocket-accept") != expected_accept:
                raise CLIError("WebSocket server returned invalid Sec-WebSocket-Accept")

            # Long-lived stream: remove short connect timeout.
            sock.settimeout(None)
            return cls(sock, leftover)
        except Exception:
            try:
                sock.close()
            except OSError:
                pass
            raise

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        with self._write_lock:
            if self._closed:
                raise OSError("websocket is closed")
            n = len(payload)
            hdr = bytearray()
            hdr.append(0x80 | (opcode & 0x0F))
            if n < 126:
                hdr.append(0x80 | n)
            elif n <= 65535:
                hdr.append(0x80 | 126)
                hdr.extend(struct.pack("!H", n))
            else:
                hdr.append(0x80 | 127)
                hdr.extend(struct.pack("!Q", n))

            mask_key = secrets.token_bytes(4)
            hdr.extend(mask_key)
            masked = bytes(payload[i] ^ mask_key[i & 3] for i in range(n))
            self._sock.sendall(bytes(hdr) + masked)

    def send_json(self, obj: Any) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self._send_frame(_OP_TEXT, raw)

    def recv_text(self) -> str:
        msg = bytearray()
        in_fragment = False
        while True:
            hdr = _recv_exact(self._sock, 2, self._buf)
            fin = bool(hdr[0] & 0x80)
            opcode = hdr[0] & 0x0F
            masked = bool(hdr[1] & 0x80)
            length = hdr[1] & 0x7F
            if length == 126:
                length = struct.unpack("!H", _recv_exact(self._sock, 2, self._buf))[0]
            elif length == 127:
                length = struct.unpack("!Q", _recv_exact(self._sock, 8, self._buf))[0]

            if length > _WS_MAX_PAYLOAD or len(msg) + length > _WS_MAX_PAYLOAD:
                self.close()
                raise CLIError("WebSocket message exceeds 16 MiB limit")

            mask_key = _recv_exact(self._sock, 4, self._buf) if masked else b""
            payload = _recv_exact(self._sock, length, self._buf) if length > 0 else b""
            if masked:
                payload = bytes(payload[i] ^ mask_key[i & 3] for i in range(length))

            if opcode == _OP_PING:
                self._send_frame(_OP_PONG, payload)
                continue
            if opcode == _OP_PONG:
                continue
            if opcode == _OP_CLOSE:
                try:
                    self._send_frame(_OP_CLOSE, b"")
                except OSError:
                    pass
                self.close()
                raise EOFError("websocket closed by peer")
            if opcode in (_OP_TEXT, _OP_BINARY):
                msg = bytearray(payload)
                if fin:
                    return msg.decode("utf-8")
                in_fragment = True
            elif opcode == _OP_CONTINUATION:
                if not in_fragment:
                    raise CLIError("unexpected WebSocket continuation frame")
                msg.extend(payload)
                if fin:
                    return msg.decode("utf-8")

    def recv_json(self) -> Dict[str, Any]:
        raw = self.recv_text()
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise CLIError("expected JSON object WebSocket frame")
        return parsed

    def close(self) -> None:
        with self._write_lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass


def _is_within_dir(root: Path, target: Path) -> bool:
    try:
        return os.path.commonpath([str(root.resolve()), str(target.resolve())]) == str(root.resolve())
    except ValueError:
        return False


def _validate_archive_rel_path(name: str) -> str:
    raw = name.strip()
    if not raw or "\x00" in raw or "\\" in raw:
        raise CLIError(f"invalid archive path {name!r}")
    if raw.startswith("/"):
        raise CLIError(f"absolute archive path rejected: {name!r}")
    clean = posixpath.normpath(raw)
    if clean.startswith("./"):
        clean = clean[2:]
    if (
        not clean
        or clean in (".", "..", ".ready", ".last_used")
        or clean.startswith("../")
        or "/../" in clean
        or clean.endswith("/..")
    ):
        raise CLIError(f"unsafe archive path rejected: {name!r}")
    return clean


def resolve_plugin_script(base_dir: Path, plugin_name: str, entry_path: str = "") -> Path:
    """Resolve a plugin Python script inside a namespace or cached plugins directory."""
    root = base_dir.resolve()

    if entry_path and entry_path.strip():
        rel = _validate_archive_rel_path(entry_path.strip().replace("\\", "/"))
        for cand in (root / rel, root / "plugins" / rel):
            resolved = cand.resolve()
            if _is_within_dir(root, resolved) and resolved.is_file():
                return resolved

    trimmed = plugin_name.strip()
    if trimmed.startswith("plugins."):
        trimmed = trimmed[len("plugins."):]
    if not trimmed:
        raise CLIError("plugin name is required")

    parts = trimmed.split(".")
    for seg in parts:
        if not seg or seg in (".", "..") or "/" in seg or "\\" in seg or "\x00" in seg:
            raise CLIError(f"invalid plugin name {plugin_name!r}")

    manifest_candidates: List[Path] = [
        root / "plugins" / Path(*parts) / "plugin.yaml",
        root / Path(*parts) / "plugin.yaml",
    ]
    if len(parts) > 1:
        manifest_candidates.extend([
            root / "plugins" / parts[0] / "plugin.yaml",
            root / parts[0] / "plugin.yaml",
        ])
    for manifest_path in manifest_candidates:
        if manifest_path.is_file():
            data = load_yaml(manifest_path.read_text(encoding="utf-8")) or {}
            if isinstance(data, dict) and data.get("script_path"):
                sp = str(data["script_path"]).strip().replace("\\", "/")
                sp_candidates = [root / sp]
                if sp.startswith("plugins/"):
                    sp_candidates.append(root / sp[len("plugins/"):])
                sp_candidates.append(manifest_path.parent / Path(sp).name)
                for cand in sp_candidates:
                    resolved = cand.resolve()
                    if _is_within_dir(root, resolved) and resolved.is_file():
                        return resolved

    direct_candidates: List[Path] = []
    if len(parts) == 1:
        direct_candidates = [
            root / "plugins" / parts[0] / f"{parts[0]}.py",
            root / "plugins" / f"{parts[0]}.py",
            root / parts[0] / f"{parts[0]}.py",
            root / f"{parts[0]}.py",
        ]
    else:
        leaf = parts[-1]
        direct_candidates = [
            root / "plugins" / Path(*parts) / f"{leaf}.py",
            root / "plugins" / Path(*parts[:-1]) / f"{leaf}.py",
            root / Path(*parts) / f"{leaf}.py",
            root / Path(*parts[:-1]) / f"{leaf}.py",
        ]
    for cand in direct_candidates:
        resolved = cand.resolve()
        if _is_within_dir(root, resolved) and resolved.is_file():
            return resolved

    raise CLIError(f"plugin script not found for plugin {plugin_name!r} under {base_dir}")


def default_plugin_cache_dir() -> Path:
    raw = os.environ.get("TRX_PLUGIN_CACHE_DIR", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path.home() / ".cache" / "trx" / "plugins").resolve()


class LocalConnectorRunner:
    """Runs a persistent WebSocket connector session executing incoming plugin/Claude calls."""

    def __init__(
        self,
        *,
        proxy_url: str,
        address: str,
        namespace_id: str,
        org_id: str = "",
        base_dir: str = ".",
        cache_dir: Optional[str] = None,
        allow_custom_plugins: Optional[bool] = None,
        allowed_plugin_namespaces: Optional[List[str]] = None,
        allow_plugin_pip_install: Optional[bool] = None,
        max_cached_versions: int = _MAX_CACHED_VERSIONS,
        max_cached_venvs: int = _MAX_CACHED_VENVS,
        venv_max_age_sec: float = _VENV_MAX_AGE_SEC,
        max_active_plugin_procs: Optional[int] = None,
        venv_builder: Optional[Callable[[Path, Path, Dict[str, str]], None]] = None,
        enable_claude: bool = False,
        claude_bin: str = "claude",
        heartbeat_sec: float = 20.0,
        stderr: TextIO = sys.stderr,
        token_loader: Callable[[], Tuple[Optional[str], str]] = load_active_token,
    ) -> None:
        self.proxy_url = proxy_url.strip()
        self.address = address.strip()
        self.namespace_id = namespace_id.strip() or "*"
        self.org_id = org_id.strip()
        self.base_dir = Path(base_dir).resolve()
        self.cache_dir = Path(cache_dir).expanduser().resolve() if cache_dir else default_plugin_cache_dir()
        if allow_custom_plugins is None:
            env_allow = os.environ.get("ALLOW_CUSTOM_PLUGINS", "").strip().lower()
            self.allow_custom_plugins = env_allow not in ("false", "0", "no")
        else:
            self.allow_custom_plugins = allow_custom_plugins
        if allowed_plugin_namespaces is None:
            raw_ns = os.environ.get("ALLOWED_PLUGIN_NAMESPACES", "")
            self.allowed_plugin_namespaces = [p.strip() for p in raw_ns.split(",") if p.strip()]
        else:
            self.allowed_plugin_namespaces = [p.strip() for p in allowed_plugin_namespaces if p.strip()]
        if allow_plugin_pip_install is None:
            env_pip = os.environ.get("ALLOW_PLUGIN_PIP_INSTALL", "").strip().lower()
            self.allow_plugin_pip_install = env_pip in ("true", "1", "yes")
        else:
            self.allow_plugin_pip_install = allow_plugin_pip_install
        self.max_cached_versions = max(1, int(max_cached_versions))
        self.max_cached_venvs = max(1, int(max_cached_venvs))
        self.venv_max_age_sec = max(1.0, float(venv_max_age_sec))
        if max_active_plugin_procs is None:
            try:
                env_max = int(os.environ.get("MAX_ACTIVE_PLUGIN_PROCS", "").strip() or "0")
            except ValueError:
                env_max = 0
            self.max_active_plugin_procs = env_max if env_max > 0 else _DEFAULT_MAX_ACTIVE_PLUGIN_PROCS
        else:
            self.max_active_plugin_procs = max(1, int(max_active_plugin_procs))
        self._plugin_sem = threading.BoundedSemaphore(self.max_active_plugin_procs)
        self._daemon_sem = threading.BoundedSemaphore(_DEFAULT_MAX_ACTIVE_DAEMON_PROCS)
        self._venv_builder = venv_builder
        self.enable_claude = enable_claude
        self.claude_bin = claude_bin
        self.heartbeat_sec = heartbeat_sec
        self.stderr = stderr
        self.token_loader = token_loader
        self._in_flight_lock = threading.Lock()
        self._in_flight: Dict[str, subprocess.Popen] = {}
        self._daemons_lock = threading.Lock()
        self._daemons_by_key: Dict[Tuple[str, str, str, str], "_RunningLocalDaemon"] = {}
        self._daemons_by_call: Dict[str, "_RunningLocalDaemon"] = {}
        self._extract_locks_mu = threading.Lock()
        self._extract_locks: Dict[str, threading.Lock] = {}
        self._ref_mu = threading.Lock()
        self._active_refs: Dict[str, int] = {}
        self._venv_refs: Dict[str, int] = {}

    def _capabilities(self) -> List[str]:
        caps = ["plugin"]
        if self.enable_claude:
            caps.append("claude")
        return caps

    def run_single_session(self, stop_event: Optional[threading.Event] = None) -> None:
        token, _ = self.token_loader()
        headers: Dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        addr = self.address
        if not addr and token:
            try:
                info = decode_token_info(token, "")
                addr = str(info.get("email") or "").strip()
            except CLIError:
                pass

        ws = WebSocketClient.connect(self.proxy_url, headers=headers)
        try:
            ws.send_json(
                {
                    "register": {
                        "address": addr,
                        "namespace_id": self.namespace_id,
                        "org_id": self.org_id,
                        "pod_name": socket.gethostname(),
                        "capabilities": self._capabilities(),
                    }
                }
            )
            ack_frame = ws.recv_json()
            ack = ack_frame.get("register_ack") or {}
            if not ack.get("accepted"):
                raise CLIError(f"connector registration rejected: {ack.get('message', 'rejected')}")

            print(
                f"Connected to {self.proxy_url} via WebSocket "
                f"(address={addr or '<jwt-email>'}, namespace={self.namespace_id})",
                file=self.stderr,
            )

            session_done = threading.Event()

            def heartbeat_loop() -> None:
                while not session_done.wait(timeout=self.heartbeat_sec):
                    if stop_event and stop_event.is_set():
                        ws.close()
                        return
                    try:
                        ws.send_json({"heartbeat": {"unix_ms": int(time.time() * 1000)}})
                    except Exception:
                        ws.close()
                        return

            hb_thread = threading.Thread(target=heartbeat_loop, daemon=True)
            hb_thread.start()

            if stop_event is not None:
                def stop_watcher() -> None:
                    while not session_done.is_set():
                        if stop_event.wait(timeout=0.1):
                            ws.close()
                            return

                threading.Thread(target=stop_watcher, daemon=True).start()

            try:
                while not (stop_event and stop_event.is_set()):
                    try:
                        frame = ws.recv_json()
                    except (EOFError, OSError):
                        if stop_event and stop_event.is_set():
                            return
                        raise
                    exec_cmd = frame.get("exec")
                    if isinstance(exec_cmd, dict):
                        threading.Thread(
                            target=self._handle_exec,
                            args=(ws, exec_cmd),
                            daemon=True,
                        ).start()
                    cancel_cmd = frame.get("cancel")
                    if isinstance(cancel_cmd, dict) and cancel_cmd.get("call_id"):
                        self._cancel_call(str(cancel_cmd["call_id"]))
                    ack_cmd = frame.get("daemon_event_ack")
                    if isinstance(ack_cmd, dict) and ack_cmd.get("call_id"):
                        self._deliver_daemon_ack(ack_cmd)
            finally:
                session_done.set()
                self._shutdown_all_daemons(reason="session_closed")
        finally:
            ws.close()

    def run_forever(self, stop_event: Optional[threading.Event] = None) -> None:
        backoff = 1.0
        while not (stop_event and stop_event.is_set()):
            started = time.monotonic()
            try:
                self.run_single_session(stop_event=stop_event)
            except KeyboardInterrupt:
                return
            except Exception as exc:
                if stop_event and stop_event.is_set():
                    return
                if time.monotonic() - started > 30.0:
                    backoff = 1.0
                print(
                    f"connector disconnected ({exc}); reconnecting in {backoff:.0f}s",
                    file=self.stderr,
                )
                if stop_event:
                    if stop_event.wait(timeout=backoff):
                        return
                else:
                    time.sleep(backoff)
                backoff = min(30.0, backoff * 2.0)

    def _cancel_call(self, call_id: str) -> None:
        with self._daemons_lock:
            daemon = self._daemons_by_call.get(call_id)
        if daemon is not None:
            daemon.stop(reason="cancelled")
            return
        with self._in_flight_lock:
            proc = self._in_flight.get(call_id)
        if proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass

    def _deliver_daemon_ack(self, ack: Dict[str, Any]) -> None:
        call_id = str(ack.get("call_id") or "")
        with self._daemons_lock:
            daemon = self._daemons_by_call.get(call_id)
        if daemon is None:
            return
        daemon.write_stdin_json(
            {
                "type": "emit_ack",
                "seq": int(ack.get("seq") or 0),
                "ok": bool(ack.get("ok")),
                "error": str(ack.get("error") or ""),
            }
        )

    def _shutdown_all_daemons(self, reason: str = "shutdown") -> None:
        with self._daemons_lock:
            active = list(self._daemons_by_call.values())
        for d in active:
            d.stop(reason=reason)
        for d in active:
            d.done.wait(timeout=float(d.grace_sec + 2))

    def _send_chunk(self, ws: WebSocketClient, call_id: str, chunk_obj: Any) -> None:
        try:
            ws.send_json(
                {
                    "chunk": {
                        "call_id": call_id,
                        "chunk_json": chunk_obj,
                        "unix_ms": int(time.time() * 1000),
                    }
                }
            )
        except Exception:
            pass

    def _send_outcome(
        self,
        ws: WebSocketClient,
        call_id: str,
        *,
        result_obj: Any = None,
        error: str = "",
        error_code: str = "",
        claude_session_id: str = "",
    ) -> None:
        outcome: Dict[str, Any] = {"call_id": call_id}
        if result_obj is not None:
            outcome["result_json"] = result_obj
        if error:
            outcome["error"] = error
        if error_code:
            outcome["error_code"] = error_code
        if claude_session_id:
            outcome["claude_session_id"] = claude_session_id
        try:
            ws.send_json({"outcome": outcome})
        except Exception:
            pass

    def _get_extract_lock(self, key: str) -> threading.Lock:
        with self._extract_locks_mu:
            lk = self._extract_locks.get(key)
            if lk is None:
                lk = threading.Lock()
                self._extract_locks[key] = lk
            return lk

    def _acquire_ref(self, ns_id: str, sha: str) -> None:
        key = f"{ns_id}/{sha}"
        with self._ref_mu:
            self._active_refs[key] = self._active_refs.get(key, 0) + 1

    def _release_ref(self, ns_id: str, sha: str) -> None:
        key = f"{ns_id}/{sha}"
        with self._ref_mu:
            cur = self._active_refs.get(key, 0)
            if cur <= 1:
                self._active_refs.pop(key, None)
            else:
                self._active_refs[key] = cur - 1

    def _is_ref_active(self, ns_id: str, sha: str) -> bool:
        key = f"{ns_id}/{sha}"
        with self._ref_mu:
            return self._active_refs.get(key, 0) > 0

    @staticmethod
    def _touch_last_used(bundle_dir: Path) -> None:
        try:
            (bundle_dir / ".last_used").write_text(f"{time.time_ns()}\n", encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _chmod_dirs_read_only(root: Path) -> None:
        dirs: List[Path] = []
        for dirpath, _dirnames, _filenames in os.walk(root):
            dirs.append(Path(dirpath))
        for d in reversed(dirs):
            os.chmod(d, 0o555)

    @staticmethod
    def _rmtree_force(path: Path) -> None:
        if not path.exists() and not path.is_symlink():
            return
        if path.is_dir() and not path.is_symlink():
            try:
                os.chmod(path, 0o755)
            except OSError:
                pass
            for dirpath, dirnames, filenames in os.walk(path, topdown=True):
                try:
                    os.chmod(dirpath, 0o755)
                except OSError:
                    pass
                for d in dirnames:
                    try:
                        os.chmod(os.path.join(dirpath, d), 0o755)
                    except OSError:
                        pass
                for f in filenames:
                    try:
                        os.chmod(os.path.join(dirpath, f), 0o644)
                    except OSError:
                        pass

        def _on_err(func: Callable[..., Any], p: str, _exc: Any) -> None:
            try:
                os.chmod(p, 0o700)
                os.chmod(os.path.dirname(p), 0o700)
                func(p)
            except OSError:
                pass

        shutil.rmtree(path, onerror=_on_err)

    def _gc_custom_bundles(self, ns_root: Path, ns_id: str, keep_sha: str) -> None:
        if self.max_cached_versions <= 0 or not ns_root.is_dir():
            return
        candidates: List[Tuple[int, str, Path]] = []
        try:
            entries = list(ns_root.iterdir())
        except OSError:
            return
        for entry in entries:
            name = entry.name
            if not _SHA256_RE.match(name) or not entry.is_dir() or entry.is_symlink():
                continue
            ts = 0
            last_used = entry / ".last_used"
            try:
                raw_ts = last_used.read_text(encoding="utf-8").strip()
                ts = int(raw_ts)
            except (OSError, ValueError):
                try:
                    ts = int(entry.stat().st_mtime * 1_000_000_000)
                except OSError:
                    ts = 0
            candidates.append((ts, name, entry))

        if len(candidates) <= self.max_cached_versions:
            return
        candidates.sort(key=lambda item: item[0], reverse=True)
        for _ts, sha, path in candidates[self.max_cached_versions :]:
            if sha == keep_sha or self._is_ref_active(ns_id, sha):
                continue
            self._rmtree_force(path)

    def _ensure_custom_bundle(self, ns_id: str, bundle_sha256: str, raw_tar_gz: Any) -> Path:
        ns_id = ns_id.strip()
        sha = bundle_sha256.strip().lower()
        if not _SAFE_ID_RE.match(ns_id):
            raise CLIError(f"invalid namespace_id {ns_id!r}")
        if not _SHA256_RE.match(sha):
            raise CLIError(f"invalid bundle_sha256 {bundle_sha256!r}")
        if not self.allow_custom_plugins:
            raise CLIError("custom plugin execution is disabled by ALLOW_CUSTOM_PLUGINS=false")
        if self.allowed_plugin_namespaces and not _matches_allowed_pattern(
            ns_id, self.allowed_plugin_namespaces
        ):
            raise CLIError(
                f"custom plugins not allowed for namespace {ns_id!r} (ALLOWED_PLUGIN_NAMESPACES)"
            )

        ns_root = self.cache_dir / "custom" / ns_id
        target_dir = ns_root / sha
        ready_file = target_dir / ".ready"
        if ready_file.is_file():
            self._touch_last_used(target_dir)
            return target_dir

        lk = self._get_extract_lock(f"{ns_id}/{sha}")
        with lk:
            if ready_file.is_file():
                self._touch_last_used(target_dir)
                return target_dir

            if not raw_tar_gz:
                raise BundleNotCachedError(f"custom plugin bundle {ns_id}@{sha[:12]} not cached")

            if isinstance(raw_tar_gz, str):
                try:
                    tar_gz_bytes = base64.b64decode(raw_tar_gz, validate=True)
                except Exception as exc:
                    raise CLIError(f"invalid base64 plugin_bundle_tar: {exc}") from exc
            elif isinstance(raw_tar_gz, (bytes, bytearray)):
                tar_gz_bytes = bytes(raw_tar_gz)
            else:
                raise CLIError("invalid plugin_bundle_tar encoding")

            if len(tar_gz_bytes) > _MAX_BUNDLE_COMPRESSED_BYTES:
                raise CLIError(
                    f"compressed plugin bundle size {len(tar_gz_bytes)} exceeds {_MAX_BUNDLE_COMPRESSED_BYTES} bytes"
                )

            try:
                with gzip.GzipFile(fileobj=io.BytesIO(tar_gz_bytes), mode="rb") as gz:
                    tar_bytes = gz.read(_MAX_BUNDLE_UNCOMPRESSED_BYTES + 1)
            except Exception as exc:
                raise CLIError(f"failed to decompress plugin_bundle_tar: {exc}") from exc

            if len(tar_bytes) > _MAX_BUNDLE_UNCOMPRESSED_BYTES:
                raise CLIError(
                    f"decompressed plugin bundle exceeds {_MAX_BUNDLE_UNCOMPRESSED_BYTES} bytes"
                )

            actual_sha = hashlib.sha256(tar_bytes).hexdigest()
            if actual_sha != sha:
                raise CLIError(f"plugin bundle sha256 mismatch: expected {sha}, got {actual_sha}")

            ns_root.mkdir(parents=True, exist_ok=True)
            tmp_dir = ns_root / f".tmp-{sha[:12]}-{secrets.token_hex(4)}"
            tmp_dir.mkdir(parents=True, exist_ok=False)
            try:
                self._extract_safe_tar(tar_bytes, tmp_dir)
                ready_tmp = tmp_dir / ".ready"
                ready_tmp.write_text("ok\n", encoding="utf-8")
                os.chmod(ready_tmp, 0o444)
                self._touch_last_used(tmp_dir)
                self._chmod_dirs_read_only(tmp_dir)
                if target_dir.exists():
                    if ready_file.is_file():
                        self._rmtree_force(tmp_dir)
                    else:
                        self._rmtree_force(target_dir)
                        os.replace(tmp_dir, target_dir)
                else:
                    os.replace(tmp_dir, target_dir)
            except Exception:
                if tmp_dir.exists():
                    self._rmtree_force(tmp_dir)
                raise

            tmp_link = ns_root / f".current-{secrets.token_hex(4)}"
            try:
                os.symlink(sha, tmp_link)
                os.replace(tmp_link, ns_root / "current")
            except OSError:
                try:
                    tmp_link.unlink()
                except OSError:
                    pass

            self._gc_custom_bundles(ns_root, ns_id, keep_sha=sha)
            return target_dir

    @staticmethod
    def _extract_safe_tar(tar_bytes: bytes, dest_dir: Path) -> None:
        dest_root = dest_dir.resolve()
        file_count = 0
        total_extracted = 0
        try:
            tf = tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:")
        except tarfile.TarError as exc:
            raise CLIError(f"invalid plugin tar archive: {exc}") from exc

        with tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                    raise CLIError(f"tar entry {member.name!r} uses disallowed file type")
                if member.isdir():
                    rel = _validate_archive_rel_path(member.name)
                    target = (dest_root / rel).resolve()
                    if not _is_within_dir(dest_root, target):
                        raise CLIError(f"tar entry escapes target directory: {member.name!r}")
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isfile():
                    raise CLIError(f"tar entry {member.name!r} has unsupported file type")

                rel = _validate_archive_rel_path(member.name)
                file_count += 1
                if file_count > _MAX_BUNDLE_FILES:
                    raise CLIError(f"plugin bundle exceeds {_MAX_BUNDLE_FILES} files")
                if member.size < 0 or total_extracted + member.size > _MAX_BUNDLE_UNCOMPRESSED_BYTES:
                    raise CLIError(
                        f"plugin bundle exceeds {_MAX_BUNDLE_UNCOMPRESSED_BYTES} uncompressed bytes"
                    )

                target = (dest_root / rel).resolve()
                if not _is_within_dir(dest_root, target):
                    raise CLIError(f"tar entry escapes target directory: {member.name!r}")
                target.parent.mkdir(parents=True, exist_ok=True)

                src = tf.extractfile(member)
                if src is None:
                    raise CLIError(f"failed to extract tar entry {member.name!r}")
                data = src.read(_MAX_BUNDLE_UNCOMPRESSED_BYTES - total_extracted + 1)
                total_extracted += len(data)
                if total_extracted > _MAX_BUNDLE_UNCOMPRESSED_BYTES:
                    raise CLIError(
                        f"plugin bundle exceeds {_MAX_BUNDLE_UNCOMPRESSED_BYTES} uncompressed bytes"
                    )
                target.write_bytes(data)
                os.chmod(target, 0o444)

    def _acquire_venv_ref(self, req_sha: str) -> None:
        if not req_sha:
            return
        with self._ref_mu:
            self._venv_refs[req_sha] = self._venv_refs.get(req_sha, 0) + 1

    def _release_venv_ref(self, req_sha: str) -> None:
        if not req_sha:
            return
        with self._ref_mu:
            cur = self._venv_refs.get(req_sha, 0)
            if cur <= 1:
                self._venv_refs.pop(req_sha, None)
            else:
                self._venv_refs[req_sha] = cur - 1

    def _is_venv_ref_active(self, req_sha: str) -> bool:
        with self._ref_mu:
            return self._venv_refs.get(req_sha, 0) > 0

    @staticmethod
    def _venv_python_path(venv_dir: Path) -> Path:
        for rel in ("bin/python3", "bin/python", "Scripts/python.exe"):
            cand = venv_dir / rel
            if cand.exists() or rel == "bin/python3":
                if cand.exists():
                    return cand
        return venv_dir / "bin" / "python3"

    @staticmethod
    def _collect_plugin_requirements(cache_dir: Path, script_path: Path) -> List[str]:
        root = cache_dir.resolve()
        candidates: List[Path] = [root / "requirements.txt"]
        script_dir = script_path.resolve().parent
        if script_dir != root and _is_within_dir(root, script_dir):
            candidates.append(script_dir / "requirements.txt")

        all_lines: List[str] = []
        for req_path in candidates:
            if not req_path.is_file():
                continue
            raw = req_path.read_text(encoding="utf-8")
            all_lines.extend(parse_and_validate_requirements(raw))
        return all_lines

    def _gc_plugin_venvs(self, venvs_root: Path, keep_sha: str) -> None:
        if not venvs_root.is_dir():
            return
        now_ns = time.time_ns()
        max_age_ns = int(self.venv_max_age_sec * 1_000_000_000)
        remaining: List[Tuple[int, str, Path]] = []
        try:
            entries = list(venvs_root.iterdir())
        except OSError:
            return

        for entry in entries:
            name = entry.name
            if not _SHA256_RE.match(name) or not entry.is_dir() or entry.is_symlink():
                continue
            if name == keep_sha or self._is_venv_ref_active(name):
                continue
            ts = 0
            last_used = entry / ".last_used"
            try:
                ts = int(last_used.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                try:
                    ts = int(entry.stat().st_mtime * 1_000_000_000)
                except OSError:
                    ts = 0
            if ts > 0 and (now_ns - ts) > max_age_ns:
                self._rmtree_force(entry)
                continue
            remaining.append((ts, name, entry))

        allowed_others = max(0, self.max_cached_venvs - 1)
        if len(remaining) <= allowed_others:
            return
        remaining.sort(key=lambda item: item[0], reverse=True)
        for _ts, sha, path in remaining[allowed_others:]:
            if self._is_venv_ref_active(sha):
                continue
            self._rmtree_force(path)

    @staticmethod
    def _default_build_venv(tmp_dir: Path, req_file: Path, env: Dict[str, str]) -> None:
        mk_res = subprocess.run(
            [sys.executable, "-m", "venv", "--system-site-packages", str(tmp_dir)],
            env=env,
            capture_output=True,
            text=True,
            timeout=_VENV_INSTALL_TIMEOUT_SEC,
        )
        if mk_res.returncode != 0:
            raise CLIError(
                f"python3 -m venv failed: {(mk_res.stderr or mk_res.stdout).strip()}"
            )
        tmp_py = LocalConnectorRunner._venv_python_path(tmp_dir)
        pip_res = subprocess.run(
            [
                str(tmp_py),
                "-m",
                "pip",
                "install",
                "--no-cache-dir",
                "--disable-pip-version-check",
                "-r",
                str(req_file),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=_VENV_INSTALL_TIMEOUT_SEC,
        )
        if pip_res.returncode != 0:
            raise CLIError(
                f"pip install failed: {(pip_res.stderr or pip_res.stdout).strip()}"
            )

    def _ensure_plugin_venv(self, req_lines: List[str], base_env: Dict[str, str]) -> Tuple[str, str]:
        canonical, req_sha = canonicalize_requirements(req_lines)
        if not req_sha:
            return sys.executable, ""

        venvs_root = self.cache_dir / "venvs"
        venv_dir = venvs_root / req_sha
        ready_file = venv_dir / ".ready"
        if ready_file.is_file():
            self._touch_last_used(venv_dir)
            return str(self._venv_python_path(venv_dir)), req_sha

        if not self.allow_plugin_pip_install:
            pkgs = ", ".join(ln for ln in canonical.strip().splitlines() if ln)
            raise CLIError(
                f"plugin requires packages from requirements.txt ({pkgs}) but "
                "ALLOW_PLUGIN_PIP_INSTALL is disabled; add these packages to "
                "BOOTSTRAP_PACKAGES_YAML or set ALLOW_PLUGIN_PIP_INSTALL=true"
            )

        lk = self._get_extract_lock(f"venv/{req_sha}")
        with lk:
            if ready_file.is_file():
                self._touch_last_used(venv_dir)
                return str(self._venv_python_path(venv_dir)), req_sha

            venvs_root.mkdir(parents=True, exist_ok=True)
            tmp_dir = venvs_root / f".tmp-{req_sha[:12]}-{secrets.token_hex(4)}"
            tmp_dir.mkdir(parents=True, exist_ok=False)
            try:
                req_file = tmp_dir / "requirements.txt"
                req_file.write_text(canonical, encoding="utf-8")

                pip_env = dict(base_env)
                pip_env.pop("PIP_BREAK_SYSTEM_PACKAGES", None)
                pip_env["PIP_USER"] = "0"
                pip_env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
                pip_env["PIP_NO_CACHE_DIR"] = "1"

                builder = self._venv_builder or self._default_build_venv
                builder(tmp_dir, req_file, pip_env)

                ready_tmp = tmp_dir / ".ready"
                ready_tmp.write_text(f"{req_sha}\n", encoding="utf-8")
                os.chmod(ready_tmp, 0o444)
                self._touch_last_used(tmp_dir)

                if venv_dir.exists():
                    if ready_file.is_file():
                        self._rmtree_force(tmp_dir)
                    else:
                        self._rmtree_force(venv_dir)
                        os.replace(tmp_dir, venv_dir)
                else:
                    os.replace(tmp_dir, venv_dir)
            except Exception:
                if tmp_dir.exists():
                    self._rmtree_force(tmp_dir)
                raise

            self._gc_plugin_venvs(venvs_root, keep_sha=req_sha)
            return str(self._venv_python_path(venv_dir)), req_sha

    def _handle_exec(self, ws: WebSocketClient, cmd: Dict[str, Any]) -> None:
        call_id = str(cmd.get("call_id") or "")
        kind = int(cmd.get("kind") or COMMAND_KIND_PLUGIN)
        timeout_sec = int(cmd.get("timeout_sec") or 300)
        if timeout_sec <= 0:
            timeout_sec = 300

        if kind == COMMAND_KIND_CLAUDE:
            self._handle_claude(ws, call_id, cmd, timeout_sec)
            return
        if kind == COMMAND_KIND_DAEMON_START:
            self._handle_daemon_start(ws, call_id, cmd)
            return
        if kind == COMMAND_KIND_DAEMON_RPC:
            self._handle_daemon_rpc(ws, call_id, cmd, timeout_sec)
            return

        self._handle_plugin(ws, call_id, cmd, timeout_sec)

    def _handle_plugin(
        self, ws: WebSocketClient, call_id: str, cmd: Dict[str, Any], timeout_sec: int
    ) -> None:
        plugin = str(cmd.get("plugin") or "")
        method = str(cmd.get("method") or "")
        ns_id = str(cmd.get("namespace_id") or self.namespace_id)
        bundle_sha = str(cmd.get("bundle_sha256") or "").strip().lower()
        entry_path = str(cmd.get("plugin_entry_path") or "").strip()
        args_json = cmd.get("args_json")
        payload_str = (
            args_json if isinstance(args_json, str) else json.dumps(args_json if args_json is not None else {})
        )

        script_path: Optional[Path] = None
        synced_cache_dir: Optional[Path] = None
        ref_acquired = False
        venv_sha = ""

        # Prefer local --dir plugins for local edit-and-test workflows; fall back
        # to content-addressed tunnel sync when bundle_sha256 is provided.
        try:
            script_path = resolve_plugin_script(self.base_dir, plugin, entry_path=entry_path)
        except CLIError as local_exc:
            if not bundle_sha:
                self._send_outcome(ws, call_id, error=str(local_exc))
                return
            try:
                synced_cache_dir = self._ensure_custom_bundle(
                    ns_id, bundle_sha, cmd.get("plugin_bundle_tar")
                )
            except BundleNotCachedError as miss_exc:
                self._send_outcome(
                    ws,
                    call_id,
                    error=str(miss_exc),
                    error_code=ERROR_CODE_BUNDLE_NOT_CACHED,
                )
                return
            except CLIError as sync_exc:
                self._send_outcome(ws, call_id, error=str(sync_exc))
                return

            self._acquire_ref(ns_id, bundle_sha)
            ref_acquired = True
            try:
                script_path = resolve_plugin_script(synced_cache_dir, plugin, entry_path=entry_path)
            except CLIError as cache_exc:
                self._release_ref(ns_id, bundle_sha)
                self._send_outcome(ws, call_id, error=str(cache_exc))
                return

        sem_acquired = False
        tmp_dir: Optional[str] = None
        try:
            if not self._plugin_sem.acquire(timeout=timeout_sec):
                self._send_outcome(
                    ws,
                    call_id,
                    error=f"timed out waiting for plugin concurrency slot (MAX_ACTIVE_PLUGIN_PROCS={self.max_active_plugin_procs})",
                )
                return
            sem_acquired = True

            tmp_dir = tempfile.mkdtemp(prefix="trx-plugin-")
            sub_env = build_plugin_env(
                os.environ,
                synced_cache_dir=synced_cache_dir,
                tmp_dir=tmp_dir,
            )

            python_bin = sys.executable
            if synced_cache_dir is not None:
                try:
                    req_lines = self._collect_plugin_requirements(synced_cache_dir, script_path)
                    if req_lines:
                        python_bin, venv_sha = self._ensure_plugin_venv(req_lines, sub_env)
                        if venv_sha:
                            self._acquire_venv_ref(venv_sha)
                except CLIError as venv_exc:
                    self._send_outcome(ws, call_id, error=str(venv_exc))
                    return

            deadline = int(time.time()) + timeout_sec
            argv = [
                python_bin,
                str(script_path),
                f"--namespace={ns_id}",
                f"--plugin={plugin}",
                f"--method={method}",
                f"--payload={payload_str}",
                f"--timeout_time={deadline}",
            ]

            popen_kwargs: Dict[str, Any] = {
                "cwd": str(self.base_dir),
                "env": sub_env,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
            }
            if os.name == "posix":
                popen_kwargs["start_new_session"] = True

            try:
                proc = subprocess.Popen(argv, **popen_kwargs)
            except OSError as exc:
                self._send_outcome(ws, call_id, error=f"failed to start plugin {plugin}: {exc}")
                return

            with self._in_flight_lock:
                self._in_flight[call_id] = proc

            timer = threading.Timer(timeout_sec, self._terminate_proc_group, args=(proc,))
            timer.start()
            try:
                final_result: Any = None
                final_error = ""
                has_result = False
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    if "chunk" in msg:
                        self._send_chunk(ws, call_id, msg["chunk"])
                    elif "result" in msg:
                        final_result = msg["result"]
                        has_result = True
                    elif "error" in msg:
                        err_val = msg["error"]
                        final_error = err_val if isinstance(err_val, str) else json.dumps(err_val)

                rc = proc.wait()
                stderr_out = proc.stderr.read().strip() if proc.stderr else ""
                if tmp_dir is not None:
                    self._rmtree_force(Path(tmp_dir))
                    tmp_dir = None
                if final_error:
                    self._send_outcome(ws, call_id, error=final_error)
                elif has_result:
                    self._send_outcome(ws, call_id, result_obj=final_result)
                elif rc != 0:
                    self._send_outcome(
                        ws,
                        call_id,
                        error=stderr_out or f"plugin {plugin} exited with code {rc}",
                    )
                else:
                    self._send_outcome(ws, call_id, result_obj={})
            finally:
                timer.cancel()
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                with self._in_flight_lock:
                    self._in_flight.pop(call_id, None)
        finally:
            if tmp_dir is not None:
                self._rmtree_force(Path(tmp_dir))
            if sem_acquired:
                self._plugin_sem.release()
            if venv_sha:
                self._release_venv_ref(venv_sha)
            if ref_acquired:
                self._release_ref(ns_id, bundle_sha)

    @staticmethod
    def _terminate_proc_group(proc: subprocess.Popen) -> None:
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGTERM)
            else:
                proc.terminate()
        except OSError:
            return
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except OSError:
                pass

    def _handle_claude(
        self, ws: WebSocketClient, call_id: str, cmd: Dict[str, Any], timeout_sec: int
    ) -> None:
        if not self.enable_claude:
            self._send_outcome(
                ws,
                call_id,
                error="local claude execution disabled (pass --enable-claude to allow)",
            )
            return
        prompt = str(cmd.get("prompt") or "")
        argv = [self.claude_bin, "-p", prompt, "--output-format", "stream-json", "--verbose"]
        try:
            proc = subprocess.Popen(
                argv,
                cwd=str(self.base_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except OSError as exc:
            self._send_outcome(ws, call_id, error=f"failed to start claude: {exc}")
            return

        with self._in_flight_lock:
            self._in_flight[call_id] = proc

        timer = threading.Timer(timeout_sec, proc.terminate)
        timer.start()
        try:
            last_result: Any = None
            session_id = ""
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(ev, dict):
                    if ev.get("session_id"):
                        session_id = str(ev["session_id"])
                    if ev.get("type") == "result":
                        last_result = ev
                    self._send_chunk(ws, call_id, ev)
            rc = proc.wait()
            stderr_out = proc.stderr.read().strip() if proc.stderr else ""
            if rc != 0:
                self._send_outcome(
                    ws,
                    call_id,
                    error=stderr_out or f"claude exited with code {rc}",
                    claude_session_id=session_id,
                )
            else:
                self._send_outcome(
                    ws,
                    call_id,
                    result_obj=last_result if last_result is not None else {},
                    claude_session_id=session_id,
                )
        finally:
            timer.cancel()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            with self._in_flight_lock:
                self._in_flight.pop(call_id, None)

    def _send_daemon_ready(self, ws: WebSocketClient, call_id: str, result_obj: Any = None) -> None:
        frame: Dict[str, Any] = {"call_id": call_id}
        if result_obj is not None:
            frame["result_json"] = result_obj
        try:
            ws.send_json({"daemon_ready": frame})
        except Exception:
            pass

    def _send_daemon_events(
        self, ws: WebSocketClient, call_id: str, seq: int, events: List[Dict[str, Any]]
    ) -> None:
        normalized: List[Dict[str, Any]] = []
        for item in events:
            if not isinstance(item, dict):
                continue
            ev_type = str(item.get("event_type") or "").strip()
            if not ev_type:
                continue
            entry: Dict[str, Any] = {
                "event_type": ev_type,
                "payload": item.get("payload") if item.get("payload") is not None else {},
            }
            ev_id = str(item.get("event_id") or "").strip()
            if ev_id:
                entry["event_id"] = ev_id
            normalized.append(entry)
        ws.send_json(
            {
                "daemon_events": {
                    "call_id": call_id,
                    "seq": seq,
                    "events": normalized,
                }
            }
        )

    def _send_daemon_heartbeat(
        self, ws: WebSocketClient, call_id: str, unix_ms: int, status_obj: Any = None
    ) -> None:
        frame: Dict[str, Any] = {
            "call_id": call_id,
            "unix_ms": unix_ms if unix_ms > 0 else int(time.time() * 1000),
        }
        if status_obj is not None:
            frame["status_json"] = status_obj
        try:
            ws.send_json({"daemon_heartbeat": frame})
        except Exception:
            pass

    def _handle_daemon_start(
        self, ws: WebSocketClient, call_id: str, cmd: Dict[str, Any]
    ) -> None:
        plugin = str(cmd.get("plugin") or "").strip()
        method = str(cmd.get("method") or "bootstrap").strip() or "bootstrap"
        ns_id = str(cmd.get("namespace_id") or self.namespace_id).strip()
        connect_node = str(cmd.get("connect_node_type") or "").strip()
        slot_key = str(cmd.get("daemon_slot_key") or "0").strip() or "0"
        slot_index = int(cmd.get("daemon_slot_index") or 0)
        total_slots = int(cmd.get("daemon_total_slots") or 1)
        generation = int(cmd.get("daemon_generation") or 1)
        grace_sec = int(cmd.get("shutdown_grace_sec") or _DEFAULT_DAEMON_GRACE_SEC)
        if grace_sec <= 0:
            grace_sec = _DEFAULT_DAEMON_GRACE_SEC
        liveness_sec = int(cmd.get("liveness_timeout_sec") or _DEFAULT_DAEMON_LIVENESS_SEC)
        if liveness_sec <= 0:
            liveness_sec = _DEFAULT_DAEMON_LIVENESS_SEC

        bundle_sha = str(cmd.get("bundle_sha256") or "").strip().lower()
        entry_path = str(cmd.get("plugin_entry_path") or "").strip()
        args_json = cmd.get("args_json")
        payload_str = (
            args_json if isinstance(args_json, str) else json.dumps(args_json if args_json is not None else {})
        )
        if not payload_str.strip():
            payload_str = "{}"

        script_path: Optional[Path] = None
        synced_cache_dir: Optional[Path] = None
        ref_acquired = False
        venv_sha = ""

        try:
            script_path = resolve_plugin_script(self.base_dir, plugin, entry_path=entry_path)
        except CLIError as local_exc:
            if not bundle_sha:
                self._send_outcome(ws, call_id, error=str(local_exc))
                return
            try:
                synced_cache_dir = self._ensure_custom_bundle(
                    ns_id, bundle_sha, cmd.get("plugin_bundle_tar")
                )
            except BundleNotCachedError as miss_exc:
                self._send_outcome(
                    ws,
                    call_id,
                    error=str(miss_exc),
                    error_code=ERROR_CODE_BUNDLE_NOT_CACHED,
                )
                return
            except CLIError as sync_exc:
                self._send_outcome(ws, call_id, error=str(sync_exc))
                return

            self._acquire_ref(ns_id, bundle_sha)
            ref_acquired = True
            try:
                script_path = resolve_plugin_script(synced_cache_dir, plugin, entry_path=entry_path)
            except CLIError as cache_exc:
                self._release_ref(ns_id, bundle_sha)
                self._send_outcome(ws, call_id, error=str(cache_exc))
                return

        key = (ns_id, connect_node, plugin, slot_key)

        # Generation fencing: reject stale generation, otherwise preempt older generation.
        with self._daemons_lock:
            existing = self._daemons_by_key.get(key)
            if existing is not None:
                if generation > 0 and existing.generation >= generation:
                    if ref_acquired:
                        self._release_ref(ns_id, bundle_sha)
                    self._send_outcome(
                        ws,
                        call_id,
                        error=f"STALE_GENERATION: daemon {key} already running generation {existing.generation} (>= {generation})",
                    )
                    return
                existing.stop(reason="preempted")

        if existing is not None:
            if not existing.done.wait(timeout=float(grace_sec + 2)):
                if ref_acquired:
                    self._release_ref(ns_id, bundle_sha)
                self._send_outcome(
                    ws,
                    call_id,
                    error=f"timed out waiting for previous generation of daemon {key} to stop",
                )
                return

        sem_acquired = False
        tmp_dir: Optional[str] = None
        daemon_rec: Optional[_RunningLocalDaemon] = None
        try:
            if not self._daemon_sem.acquire(timeout=30.0):
                self._send_outcome(
                    ws,
                    call_id,
                    error=f"timed out waiting for daemon concurrency slot (max={_DEFAULT_MAX_ACTIVE_DAEMON_PROCS})",
                )
                return
            sem_acquired = True

            tmp_dir = tempfile.mkdtemp(prefix="trx-daemon-")
            sub_env = build_plugin_env(
                os.environ,
                synced_cache_dir=synced_cache_dir,
                tmp_dir=tmp_dir,
            )
            env_vars = cmd.get("env_vars")
            if isinstance(env_vars, dict):
                for ek, ev in env_vars.items():
                    ek_s = str(ek or "").strip()
                    if not ek_s or _is_blocked_plugin_env_key(ek_s):
                        continue
                    sub_env[ek_s] = str(ev if ev is not None else "")

            python_bin = sys.executable
            if synced_cache_dir is not None:
                try:
                    req_lines = self._collect_plugin_requirements(synced_cache_dir, script_path)
                    if req_lines:
                        python_bin, venv_sha = self._ensure_plugin_venv(req_lines, sub_env)
                        if venv_sha:
                            self._acquire_venv_ref(venv_sha)
                except CLIError as venv_exc:
                    self._send_outcome(ws, call_id, error=str(venv_exc))
                    return

            payload_file = Path(tmp_dir) / ".trx_daemon_payload.json"
            payload_file.write_text(payload_str, encoding="utf-8")
            os.chmod(payload_file, 0o600)
            sub_env["TRX_PLUGIN_PAYLOAD_FILE"] = str(payload_file)

            argv = [
                python_bin,
                str(script_path),
                "--mode=daemon",
                f"--namespace={ns_id}",
                f"--connect-node={connect_node}",
                f"--plugin={plugin}",
                f"--method={method}",
                f"--slot-key={slot_key}",
                f"--slot-index={slot_index}",
                f"--total-slots={total_slots}",
                f"--generation={generation}",
                f"--shutdown-grace-sec={grace_sec}",
                f"--payload-file={payload_file}",
            ]

            popen_kwargs: Dict[str, Any] = {
                "cwd": str(self.base_dir),
                "env": sub_env,
                "stdin": subprocess.PIPE,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "bufsize": 1,
            }
            if os.name == "posix":
                popen_kwargs["start_new_session"] = True

            try:
                proc = subprocess.Popen(argv, **popen_kwargs)
            except OSError as exc:
                self._send_outcome(ws, call_id, error=f"failed to start daemon {plugin}: {exc}")
                return

            daemon_rec = _RunningLocalDaemon(
                key=key,
                call_id=call_id,
                generation=generation,
                grace_sec=grace_sec,
                proc=proc,
            )
            with self._daemons_lock:
                self._daemons_by_key[key] = daemon_rec
                if call_id:
                    self._daemons_by_call[call_id] = daemon_rec

            stderr_lines: List[str] = []

            def read_stderr() -> None:
                if not proc.stderr:
                    return
                for ln in proc.stderr:
                    txt = ln.rstrip("\r\n")
                    if txt:
                        stderr_lines.append(txt)
                        if len(stderr_lines) > 80:
                            del stderr_lines[:40]

            stderr_t = threading.Thread(target=read_stderr, daemon=True)
            stderr_t.start()

            liveness_killed = threading.Event()
            proc_done = threading.Event()

            def watchdog() -> None:
                while not proc_done.wait(timeout=min(5.0, max(0.5, liveness_sec / 4.0))):
                    if time.monotonic() - daemon_rec.last_activity > float(liveness_sec):
                        liveness_killed.set()
                        daemon_rec.stop(reason="liveness_timeout")
                        return

            wd_t = threading.Thread(target=watchdog, daemon=True)
            wd_t.start()

            fatal_err = ""
            assert proc.stdout is not None
            try:
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    daemon_rec.touch()
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    mtype = str(msg.get("type") or "")
                    if mtype == "ready":
                        daemon_rec.mark_ready()
                        self._send_daemon_ready(ws, call_id, msg.get("result"))
                    elif mtype == "emit_events":
                        seq = int(msg.get("seq") or 0)
                        evs = msg.get("events")
                        if isinstance(evs, list):
                            try:
                                self._send_daemon_events(ws, call_id, seq, evs)
                            except Exception as exc:
                                daemon_rec.write_stdin_json(
                                    {"type": "emit_ack", "seq": seq, "ok": False, "error": str(exc)}
                                )
                    elif mtype == "heartbeat":
                        self._send_daemon_heartbeat(
                            ws,
                            call_id,
                            int(msg.get("unix_ms") or 0),
                            msg.get("status"),
                        )
                    elif mtype == "rpc_result":
                        rpc_id = str(msg.get("call_id") or "")
                        daemon_rec.resolve_rpc(rpc_id, result=msg.get("result"), error="")
                    elif mtype == "rpc_error":
                        rpc_id = str(msg.get("call_id") or "")
                        err_val = msg.get("error")
                        err_str = err_val if isinstance(err_val, str) else json.dumps(err_val)
                        daemon_rec.resolve_rpc(rpc_id, result=None, error=err_str or "rpc_error")
                    elif mtype == "fatal":
                        code = str(msg.get("code") or "FATAL")
                        m = str(msg.get("message") or "daemon reported fatal error")
                        fatal_err = f"{code}: {m}"

                rc = proc.wait()
            finally:
                proc_done.set()
                stderr_t.join(timeout=1.0)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

            if liveness_killed.is_set():
                self._send_outcome(
                    ws,
                    call_id,
                    error=f"LIVENESS_TIMEOUT: daemon {plugin}[{slot_key}] silent for >{liveness_sec}s",
                )
            elif fatal_err:
                self._send_outcome(ws, call_id, error=fatal_err)
            elif daemon_rec.stopped.is_set():
                self._send_outcome(ws, call_id, result_obj={"stopped": True})
            elif rc != 0:
                tail = "\n".join(stderr_lines[-10:]).strip()
                self._send_outcome(
                    ws,
                    call_id,
                    error=tail or f"daemon {plugin}[{slot_key}] exited with code {rc}",
                )
            else:
                self._send_outcome(ws, call_id, result_obj={"stopped": True})
        finally:
            if daemon_rec is not None:
                daemon_rec.close_all_waiters("daemon stopped")
                with self._daemons_lock:
                    if self._daemons_by_key.get(key) is daemon_rec:
                        self._daemons_by_key.pop(key, None)
                    if call_id and self._daemons_by_call.get(call_id) is daemon_rec:
                        self._daemons_by_call.pop(call_id, None)
                daemon_rec.done.set()
            if tmp_dir is not None:
                self._rmtree_force(Path(tmp_dir))
            if sem_acquired:
                self._daemon_sem.release()
            if venv_sha:
                self._release_venv_ref(venv_sha)
            if ref_acquired:
                self._release_ref(ns_id, bundle_sha)

    def _handle_daemon_rpc(
        self, ws: WebSocketClient, call_id: str, cmd: Dict[str, Any], timeout_sec: int
    ) -> None:
        ns_id = str(cmd.get("namespace_id") or self.namespace_id).strip()
        connect_node = str(cmd.get("connect_node_type") or "").strip()
        plugin = str(cmd.get("plugin") or "").strip()
        method = str(cmd.get("method") or "").strip()
        slot_key = str(cmd.get("daemon_slot_key") or "0").strip() or "0"
        args_json = cmd.get("args_json")
        if isinstance(args_json, str):
            try:
                payload_obj = json.loads(args_json) if args_json.strip() else {}
            except json.JSONDecodeError as exc:
                self._send_outcome(ws, call_id, error=f"INVALID_ARGUMENT: invalid rpc payload: {exc}")
                return
        elif args_json is None:
            payload_obj = {}
        else:
            payload_obj = args_json

        key = (ns_id, connect_node, plugin, slot_key)
        with self._daemons_lock:
            daemon = self._daemons_by_key.get(key)
        if daemon is None:
            self._send_outcome(
                ws,
                call_id,
                error=f"UNAVAILABLE: resident daemon {plugin}[{slot_key}] not running on local connector",
            )
            return

        res_obj, err_str = daemon.invoke_rpc(call_id, method, payload_obj, timeout_sec)
        if err_str:
            self._send_outcome(ws, call_id, error=err_str)
        else:
            self._send_outcome(ws, call_id, result_obj=res_obj if res_obj is not None else {})


class _RunningLocalDaemon:
    """Tracks a single resident Python daemon subprocess inside LocalConnectorRunner."""

    def __init__(
        self,
        *,
        key: Tuple[str, str, str, str],
        call_id: str,
        generation: int,
        grace_sec: int,
        proc: subprocess.Popen,
    ) -> None:
        self.key = key
        self.call_id = call_id
        self.generation = generation
        self.grace_sec = max(1, grace_sec)
        self.proc = proc
        self.done = threading.Event()
        self.stopped = threading.Event()
        self.last_activity = time.monotonic()
        self._stdin_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._ready = False
        self._closed = False
        self._queued_rpcs: List[Dict[str, Any]] = []
        self._rpc_waiters: Dict[str, Tuple[threading.Event, Dict[str, Any]]] = {}

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def write_stdin_json(self, frame: Dict[str, Any]) -> bool:
        line = json.dumps(frame, separators=(",", ":")) + "\n"
        with self._stdin_lock:
            if self.proc.stdin is None or self.proc.stdin.closed:
                return False
            try:
                self.proc.stdin.write(line)
                self.proc.stdin.flush()
                return True
            except OSError:
                return False

    def mark_ready(self) -> None:
        with self._state_lock:
            if self._ready or self._closed:
                return
            self._ready = True
            queued = list(self._queued_rpcs)
            self._queued_rpcs.clear()
        for q in queued:
            if not self.write_stdin_json(q):
                self.resolve_rpc(str(q.get("call_id") or ""), result=None, error="daemon stdin closed")

    def invoke_rpc(
        self, call_id: str, method: str, payload_obj: Any, timeout_sec: int
    ) -> Tuple[Any, str]:
        ev = threading.Event()
        box: Dict[str, Any] = {}
        frame = {
            "type": "rpc",
            "call_id": call_id,
            "method": method,
            "payload": payload_obj,
            "timeout_time": int(time.time()) + max(1, timeout_sec),
        }
        send_now = False
        with self._state_lock:
            if self._closed:
                return None, "daemon stopped"
            self._rpc_waiters[call_id] = (ev, box)
            if self._ready:
                send_now = True
            else:
                self._queued_rpcs.append(frame)

        if send_now and not self.write_stdin_json(frame):
            self.resolve_rpc(call_id, result=None, error="daemon stdin closed")

        if not ev.wait(timeout=float(max(1, timeout_sec))):
            with self._state_lock:
                self._rpc_waiters.pop(call_id, None)
            return None, f"DEADLINE_EXCEEDED: daemon RPC {method} timed out after {timeout_sec}s"
        return box.get("result"), str(box.get("error") or "")

    def resolve_rpc(self, call_id: str, *, result: Any, error: str) -> None:
        with self._state_lock:
            waiter = self._rpc_waiters.pop(call_id, None)
        if waiter is None:
            return
        ev, box = waiter
        box["result"] = result
        box["error"] = error
        ev.set()

    def close_all_waiters(self, reason: str) -> None:
        with self._state_lock:
            self._closed = True
            waiters = list(self._rpc_waiters.values())
            self._rpc_waiters.clear()
            self._queued_rpcs.clear()
        for ev, box in waiters:
            box["result"] = None
            box["error"] = reason
            ev.set()

    def stop(self, reason: str = "shutdown") -> None:
        if self.stopped.is_set():
            return
        self.stopped.set()
        self.write_stdin_json({"type": "shutdown", "reason": reason})
        with self._stdin_lock:
            if self.proc.stdin is not None and not self.proc.stdin.closed:
                try:
                    self.proc.stdin.close()
                except OSError:
                    pass

        def _escalate() -> None:
            try:
                if os.name == "posix":
                    os.killpg(self.proc.pid, signal.SIGTERM)
                else:
                    self.proc.terminate()
            except OSError:
                return
            try:
                self.proc.wait(timeout=float(self.grace_sec))
            except subprocess.TimeoutExpired:
                try:
                    if os.name == "posix":
                        os.killpg(self.proc.pid, signal.SIGKILL)
                    else:
                        self.proc.kill()
                except OSError:
                    pass

        threading.Thread(target=_escalate, daemon=True).start()


def default_proxy_url() -> str:
    return env_first("TRX_CONNECTOR_PROXY_URL", "TRX_CONNECTOR_PROXY_ADDR", "ws://localhost:8003/connect")


def cmd_connect(args: argparse.Namespace, _stdout: TextIO, stderr: TextIO) -> None:
    proxy_url = (args.proxy or "").strip()
    if not proxy_url:
        raise CLIError("--proxy (or TRX_CONNECTOR_PROXY_URL) is required")
    if not proxy_url.lower().startswith(("ws://", "wss://")):
        raise CLIError(
            f"Python connect uses WebSocket URLs (ws:// or wss://); got {proxy_url!r}. "
            "For gRPC host:port endpoints, use the Go agent-pod/trx-cli connector or point to the ws:// / wss:// URL."
        )

    runner = LocalConnectorRunner(
        proxy_url=proxy_url,
        address=args.address,
        namespace_id=args.namespace,
        org_id=args.org,
        base_dir=args.dir,
        enable_claude=args.enable_claude,
        claude_bin=args.claude_bin,
        stderr=stderr,
    )
    runner.run_forever()
