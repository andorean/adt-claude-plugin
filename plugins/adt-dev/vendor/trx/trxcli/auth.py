"""Keycloak OIDC login flows, token file resolution, and local JWT inspection.

Mirrors trx2/cmd/cli/auth.go so tokens stored by either the Go or Python CLI
are interchangeable.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.server
import json
import os
import platform
import secrets
import stat
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, TextIO, Tuple

from .errors import (
    CLIError,
    DEFAULT_CLIENT_ID,
    DEFAULT_ISSUER_URL,
    DEFAULT_PERMISSION_CLIENTS,
    TOKEN_FILE_ENV,
    clean_base_url,
    env_first,
)
from .http_client import http_request, post_token_form, post_token_json

_DEFAULT_REFRESH_LEEWAY_SEC = 30.0
_DEFAULT_TOKEN_TTL_SEC = 300.0
_SERVICE_ACCOUNT_USERNAME_PREFIX = "service-account-"

_OIDC_DISCOVERY_LOCK = threading.Lock()
_OIDC_DISCOVERY_CACHE: Dict[str, Dict[str, str]] = {}


def clear_oidc_discovery_cache() -> None:
    """Clear cached OIDC discovery metadata (primarily for tests)."""
    with _OIDC_DISCOVERY_LOCK:
        _OIDC_DISCOVERY_CACHE.clear()


def fallback_oidc_endpoints(issuer_url: str) -> Dict[str, str]:
    """Convention-based OIDC endpoints when /.well-known/openid-configuration is unavailable."""
    issuer = clean_base_url(issuer_url)
    if not issuer:
        return {}
    if "/realms/" in issuer:
        return {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/protocol/openid-connect/auth",
            "token_endpoint": f"{issuer}/protocol/openid-connect/token",
            "device_authorization_endpoint": f"{issuer}/protocol/openid-connect/auth/device",
            "end_session_endpoint": f"{issuer}/protocol/openid-connect/logout",
            "jwks_uri": f"{issuer}/protocol/openid-connect/certs",
        }
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/oauth2/authorize",
        "token_endpoint": f"{issuer}/oauth2/token",
        "device_authorization_endpoint": f"{issuer}/oauth2/device_authorization",
        "end_session_endpoint": f"{issuer}/oauth2/logout",
        "jwks_uri": f"{issuer}/.well-known/jwks.json",
    }


def discover_oidc_endpoints(issuer_url: str, timeout: float = 10.0) -> Dict[str, str]:
    """Discover OIDC endpoints via /.well-known/openid-configuration with safe fallback."""
    issuer = clean_base_url(issuer_url)
    if not issuer:
        return {}
    with _OIDC_DISCOVERY_LOCK:
        cached = _OIDC_DISCOVERY_CACHE.get(issuer)
        if cached is not None:
            return dict(cached)

    endpoints = fallback_oidc_endpoints(issuer)
    discovered_ok = False
    try:
        status, _, body = http_request(
            "GET",
            f"{issuer}/.well-known/openid-configuration",
            headers={"Accept": "application/json"},
            timeout=timeout,
        )
        if 200 <= status <= 299:
            data = json.loads(body.decode("utf-8", errors="replace"))
            if isinstance(data, dict):
                for key in (
                    "issuer",
                    "authorization_endpoint",
                    "token_endpoint",
                    "device_authorization_endpoint",
                    "end_session_endpoint",
                    "jwks_uri",
                ):
                    val = str(data.get(key) or "").strip()
                    if val:
                        endpoints[key] = val.rstrip("/") if key == "issuer" else val
                discovered_ok = True
    except (CLIError, json.JSONDecodeError, ValueError):
        pass

    if discovered_ok:
        with _OIDC_DISCOVERY_LOCK:
            _OIDC_DISCOVERY_CACHE[issuer] = dict(endpoints)
    return endpoints


class ClientCredentialsTokenProvider:
    """Thread-safe in-memory OAuth2 client_credentials token cache with auto-refresh."""

    def __init__(
        self,
        token_url: str = "",
        client_id: str = "",
        client_secret: str = "",
        scopes: str = "",
        refresh_leeway: float = _DEFAULT_REFRESH_LEEWAY_SEC,
        now_fn=None,
        issuer_url: str = "",
    ) -> None:
        self.token_url = token_url.strip()
        self.issuer_url = clean_base_url(issuer_url)
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.scopes = scopes.strip()
        self.refresh_leeway = refresh_leeway if refresh_leeway > 0 else _DEFAULT_REFRESH_LEEWAY_SEC
        self._now = now_fn or time.time
        self._lock = threading.Lock()
        self._resolved_token_url: str = ""
        self._token: str = ""
        self._expires_at: float = 0.0

    def invalidate(self) -> None:
        with self._lock:
            self._token = ""
            self._expires_at = 0.0

    def get_token(self) -> str:
        with self._lock:
            now = self._now()
            if self._token and now + self.refresh_leeway < self._expires_at:
                return self._token

            if not self.client_id or not self.client_secret:
                raise CLIError("client_credentials requires TRX_CLIENT_ID and TRX_CLIENT_SECRET")

            target_token_url = self.token_url
            if not target_token_url:
                if not self._resolved_token_url:
                    issuer = self.issuer_url or DEFAULT_ISSUER_URL
                    self._resolved_token_url = discover_oidc_endpoints(issuer).get(
                        "token_endpoint", ""
                    )
                target_token_url = self._resolved_token_url

            form: Dict[str, str] = {
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            }
            if self.scopes:
                form["scope"] = self.scopes

            res, _, err = post_token_form(target_token_url, form)
            if err:
                raise CLIError(
                    f"client_credentials token request failed ({target_token_url}): {err}"
                )
            tok = str(res.get("access_token") or "").strip()
            if not tok:
                raise CLIError("token endpoint returned an empty access_token")

            raw_exp = res.get("expires_in")
            try:
                ttl = float(raw_exp) if raw_exp is not None else _DEFAULT_TOKEN_TTL_SEC
            except (TypeError, ValueError):
                ttl = _DEFAULT_TOKEN_TTL_SEC
            if ttl <= 0:
                ttl = _DEFAULT_TOKEN_TTL_SEC

            self._token = tok
            self._expires_at = self._now() + ttl
            return tok


_CC_CACHE_LOCK = threading.Lock()
_CC_PROVIDERS: Dict[Tuple[str, str, str, str, str], ClientCredentialsTokenProvider] = {}


def clear_client_credentials_cache() -> None:
    """Clear cached client_credentials token providers (primarily for tests)."""
    with _CC_CACHE_LOCK:
        _CC_PROVIDERS.clear()


def _client_credentials_from_env() -> Optional[ClientCredentialsTokenProvider]:
    client_id = os.environ.get("TRX_CLIENT_ID", "").strip()
    client_secret = os.environ.get("TRX_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        return None
    token_url = os.environ.get("TRX_TOKEN_URL", "").strip()
    issuer = ""
    if not token_url:
        issuer = clean_base_url(
            env_first("TRX_AUTH_ISSUER_URL", "AUTH_ISSUER_URL", DEFAULT_ISSUER_URL)
        )
    scopes = os.environ.get("TRX_CLIENT_SCOPES", "").strip()
    key = (token_url, issuer, client_id, client_secret, scopes)
    with _CC_CACHE_LOCK:
        provider = _CC_PROVIDERS.get(key)
        if provider is None:
            provider = ClientCredentialsTokenProvider(
                token_url=token_url,
                issuer_url=issuer,
                client_id=client_id,
                client_secret=client_secret,
                scopes=scopes,
            )
            _CC_PROVIDERS[key] = provider
        return provider


def default_token_file_path() -> Path:
    """Return `~/.config/trx/token` (honoring `XDG_CONFIG_HOME` when set)."""
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / "trx" / "token"
    return Path.home() / ".config" / "trx" / "token"


def resolve_token_file() -> Tuple[Optional[Path], bool]:
    """Determine which token file to read for outgoing requests:
    - TRX_TOKEN_FILE set and non-empty -> must read that exact file (required=True).
    - TRX_TOKEN_FILE explicitly set to "" -> anonymous mode (required=False).
    - TRX_TOKEN_FILE unset -> use ~/.config/trx/token if present; else anonymous.
    """
    if TOKEN_FILE_ENV in os.environ:
        raw = os.environ[TOKEN_FILE_ENV].strip()
        if not raw:
            return None, False
        return Path(raw), True

    def_path = default_token_file_path()
    if def_path.exists():
        return def_path, True
    return None, False


def resolve_write_token_path(flag_path: str) -> Path:
    """Determine destination token file for `login` and `logout`."""
    if flag_path and flag_path.strip():
        return Path(flag_path.strip())
    env_path = os.environ.get(TOKEN_FILE_ENV, "").strip()
    if env_path:
        return Path(env_path)
    return default_token_file_path()


def write_token_file(path: Path, token: str) -> None:
    """Atomically write token with mode 0600 inside a 0700 parent directory."""
    tok = token.strip()
    if not tok:
        raise CLIError("cannot write empty token")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(prefix=".token-", dir=str(path.parent))
    try:
        os.chmod(tmp_name, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(tok + "\n")
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_token_file(path: Path) -> Tuple[str, str]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CLIError(f"failed to read {TOKEN_FILE_ENV} ({path}): {exc}") from exc
    token = raw.strip()
    if not token:
        raise CLIError(f"{TOKEN_FILE_ENV} points to an empty file: {path}")
    return token, str(path)


def load_active_token() -> Tuple[Optional[str], str]:
    """Load the active Bearer token for an outgoing HTTP or connector request.

    Precedence:
      1. Explicit TRX_TOKEN_FILE env var (empty string forces anonymous mode).
      2. Auto-refreshing OAuth2 client_credentials (TRX_CLIENT_ID + TRX_CLIENT_SECRET).
      3. Default ~/.config/trx/token if present; otherwise anonymous.
    """
    if TOKEN_FILE_ENV in os.environ:
        raw = os.environ[TOKEN_FILE_ENV].strip()
        if not raw:
            return None, ""
        return _read_token_file(Path(raw))

    cc = _client_credentials_from_env()
    if cc is not None:
        return cc.get_token(), f"client_credentials:{cc.client_id}"

    path, required = resolve_token_file()
    if not required or path is None:
        return None, ""
    return _read_token_file(path)


def decode_token_info(token: str, token_file: str, now: Optional[float] = None) -> Dict[str, Any]:
    """Decode non-sensitive JWT claims for local status reporting (signature verified server-side)."""
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise CLIError("token is not a valid JWT")
    seg = parts[1]
    padded = seg + "=" * (-len(seg) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        claims = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise CLIError(f"decode JWT payload: {exc}") from exc
    if not isinstance(claims, dict):
        raise CLIError("JWT payload is not a JSON object")

    cur_now = time.time() if now is None else now
    info: Dict[str, Any] = {"token_file": token_file}
    pref = str(claims.get("preferred_username") or "").strip()
    acct_type = str(claims.get("account_type") or "").strip().lower()
    if acct_type == "service_account" or pref.startswith(_SERVICE_ACCOUNT_USERNAME_PREFIX):
        info["kind"] = "service_account"
        cid = (
            str(claims.get("client_id") or "").strip()
            or str(claims.get("azp") or "").strip()
            or pref[len(_SERVICE_ACCOUNT_USERNAME_PREFIX) :]
        )
        if cid:
            info["client_id"] = cid
    else:
        info["kind"] = "user"

    for src, dst in (
        ("email", "email"),
        ("sub", "sub"),
        ("preferred_username", "preferred_username"),
        ("iss", "issuer"),
    ):
        if isinstance(claims.get(src), str) and claims[src]:
            info[dst] = claims[src]

    permissions = _extract_permissions(claims)
    if permissions:
        info["permissions"] = permissions

    expired = False
    exp = claims.get("exp")
    if isinstance(exp, (int, float)):
        exp_ts = int(exp)
        info["expires_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(exp_ts))
        expired = exp_ts <= cur_now
    info["expired"] = expired
    return info


def _extract_permissions(claims: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    seen = set()

    def add_val(raw_val: str) -> None:
        val = raw_val.strip()
        if val and val not in seen:
            seen.add(val)
            out.append(val)

    def add_from(container: Any) -> None:
        if not isinstance(container, dict):
            return
        raw_roles = container.get("roles")
        if not isinstance(raw_roles, list):
            return
        for item in raw_roles:
            if isinstance(item, str):
                add_val(item)

    ra = claims.get("resource_access")
    if isinstance(ra, dict):
        raw_clients = env_first("AUTH_PERMISSION_CLIENTS", DEFAULT_PERMISSION_CLIENTS)
        for part in raw_clients.split(","):
            client_name = part.strip()
            if client_name:
                add_from(ra.get(client_name))

    groups = claims.get("groups")
    if isinstance(groups, list):
        for item in groups:
            if isinstance(item, str):
                add_val(item.strip().lstrip("/"))

    orgs = claims.get("orgs")
    if isinstance(orgs, dict):
        for raw_slug, raw_org in orgs.items():
            slug = str(raw_slug or "").strip()
            if not slug or not isinstance(raw_org, dict):
                continue
            add_val(f"org:{slug}")
            if raw_org.get("is_admin") is True:
                add_val(f"org:{slug}/admin/a:write")
            raw_groups = raw_org.get("groups")
            if isinstance(raw_groups, list):
                for item in raw_groups:
                    if isinstance(item, str) and item.strip():
                        add_val(f"org:{slug}/{item.strip()}")
            raw_perms = raw_org.get("permissions")
            if isinstance(raw_perms, list):
                for item in raw_perms:
                    if not isinstance(item, str) or not item.strip():
                        continue
                    p = item.strip()
                    if ":" in p:
                        res, act = p.split(":", 1)
                        if res and act:
                            add_val(f"org:{slug}/{res}/a:{act}")
                            continue
                    add_val(p)
    return out


def _generate_pkce() -> Tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _open_browser(target_url: str) -> None:
    system = platform.system().lower()
    try:
        if system == "darwin":
            subprocess.Popen(["open", target_url])
        elif system == "linux":
            subprocess.Popen(["xdg-open", target_url])
        elif system == "windows":
            subprocess.Popen(["cmd", "/c", "start", target_url])
    except OSError:
        pass


def login_browser_pkce(
    issuer_url: str,
    client_id: str,
    client_secret: str,
    scopes: str,
    port: int,
    no_browser: bool,
    timeout_sec: float,
    stderr: TextIO,
    token_proxy_url: str = "",
    authorization_endpoint: str = "",
) -> str:
    """Interactive Authorization Code + PKCE (S256) flow with a localhost callback server."""
    endpoints = discover_oidc_endpoints(issuer_url)
    auth_endpoint = authorization_endpoint.strip() or endpoints["authorization_endpoint"]
    token_endpoint = endpoints["token_endpoint"]
    verifier, challenge = _generate_pkce()
    state = base64.urlsafe_b64encode(secrets.token_bytes(24)).rstrip(b"=").decode("ascii")

    result: Dict[str, Any] = {}
    done = threading.Event()

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_error(404)
                return
            qs = urllib.parse.parse_qs(parsed.query)
            err = (qs.get("error") or [""])[0]
            if err:
                desc = (qs.get("error_description") or [""])[0]
                result["error"] = f"keycloak auth error ({err}): {desc}"
                self.send_response(400)
                self.end_headers()
                self.wfile.write(f"Login failed: {err} {desc}".encode("utf-8"))
                done.set()
                return
            if (qs.get("state") or [""])[0] != state:
                result["error"] = "OAuth state mismatch"
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"State mismatch")
                done.set()
                return
            code = (qs.get("code") or [""])[0]
            if not code:
                result["error"] = "callback missing code"
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Missing authorization code")
                done.set()
                return
            result["code"] = code
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                b"<html><body><h3>TRX CLI login complete.</h3>"
                b"<p>You can close this tab and return to your terminal.</p></body></html>"
            )
            done.set()

    httpd = http.server.HTTPServer(("127.0.0.1", port), CallbackHandler)
    actual_port = httpd.server_address[1]
    redirect_uri = f"http://127.0.0.1:{actual_port}/callback"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        auth_params = urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "scope": scopes,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        auth_url = f"{auth_endpoint}?{auth_params}"
        print(f"Open this URL in your browser to log in:\n  {auth_url}", file=stderr)
        if not no_browser:
            _open_browser(auth_url)

        if not done.wait(timeout=timeout_sec):
            raise CLIError("browser login timed out")
    finally:
        httpd.shutdown()
        httpd.server_close()

    if result.get("error"):
        raise CLIError(result["error"])

    form: Dict[str, str] = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": result["code"],
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    }
    if client_secret:
        form["client_secret"] = client_secret
    if token_proxy_url:
        tok, _, err = post_token_json(token_proxy_url, form)
    else:
        tok, _, err = post_token_form(token_endpoint, form)
    if err:
        raise CLIError(err)
    return str(tok["access_token"])


def login_device_code(
    issuer_url: str,
    client_id: str,
    client_secret: str,
    scopes: str,
    timeout_sec: float,
    stderr: TextIO,
) -> str:
    """Headless OAuth 2.0 Device Authorization Grant flow."""
    endpoints = discover_oidc_endpoints(issuer_url)
    form: Dict[str, str] = {"client_id": client_id}
    if client_secret:
        form["client_secret"] = client_secret
    if scopes.strip():
        form["scope"] = scopes.strip()

    status, status_text, body = http_request(
        "POST",
        endpoints["device_authorization_endpoint"],
        body=urllib.parse.urlencode(form).encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    if not (200 <= status <= 299):
        raise CLIError(
            f"device authorization failed ({status_text}): {body.decode('utf-8', errors='replace').strip()}"
        )
    try:
        dev = json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise CLIError(f"parse device authorization response: {exc}") from exc

    device_code = dev.get("device_code", "")
    if not device_code:
        raise CLIError("device authorization response missing device_code")

    if dev.get("verification_uri_complete"):
        print(
            f"Open this URL in your browser to authenticate:\n  {dev['verification_uri_complete']}",
            file=stderr,
        )
    else:
        print(
            f"Open {dev.get('verification_uri', '')} and enter code: {dev.get('user_code', '')}",
            file=stderr,
        )

    raw_interval = dev.get("interval")
    try:
        interval = float(raw_interval) if raw_interval is not None else 5.0
    except (TypeError, ValueError):
        interval = 5.0
    if interval <= 0:
        interval = 5.0

    deadline = time.monotonic() + timeout_sec
    poll_form: Dict[str, str] = {
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        "client_id": client_id,
        "device_code": device_code,
    }
    if client_secret:
        poll_form["client_secret"] = client_secret
    token_url = endpoints["token_endpoint"]

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CLIError("device login timed out")
        time.sleep(min(interval, remaining))

        res, _, err = post_token_form(token_url, poll_form)
        if err is None:
            return str(res["access_token"])
        code = res.get("error", "")
        if code == "authorization_pending":
            continue
        if code == "slow_down":
            interval += 5.0
            continue
        raise CLIError(err)


def discover_auth_config(server_url: str) -> Dict[str, str]:
    """Fetch public OIDC login settings from a TRX console or ADT Control origin."""
    parsed = urllib.parse.urlparse(server_url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise CLIError(f"invalid --server URL {server_url!r} (expected http:// or https://)")
    origin = f"{parsed.scheme}://{parsed.netloc}"

    for path in ("/trx/console/console-api/auth-config", "/api/cli/auth-config"):
        try:
            status, _, body = http_request("GET", origin + path, timeout=10.0)
        except CLIError:
            continue
        if not (200 <= status <= 299):
            continue
        try:
            data = json.loads(body.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        issuer = str(data.get("issuer_url") or data.get("issuer") or "").strip().rstrip("/")
        client_id = str(data.get("client_id") or "").strip()
        proxy_path = str(
            data.get("token_proxy_path") or data.get("oidc_token_proxy_path") or ""
        ).strip()
        token_proxy = ""
        if proxy_path:
            token_proxy = (
                proxy_path
                if proxy_path.startswith(("http://", "https://"))
                else origin + "/" + proxy_path.lstrip("/")
            )
        auth_endpoint = str(data.get("authorization_endpoint") or "").strip()
        if issuer or client_id or token_proxy:
            return {
                "issuer_url": issuer,
                "client_id": client_id,
                "token_proxy": token_proxy,
                "authorization_endpoint": auth_endpoint,
            }
    raise CLIError(
        f"could not discover OIDC config from {origin} "
        "(tried /trx/console/console-api/auth-config and /api/cli/auth-config)"
    )


def cmd_login(args: argparse.Namespace, stdin: TextIO, stdout: TextIO, stderr: TextIO) -> None:
    issuer_url = clean_base_url(args.issuer)
    client_id = args.client_id.strip()
    token_proxy_url = clean_base_url(getattr(args, "token_proxy", "") or "")
    server_url = (getattr(args, "server", "") or "").strip()

    authorization_endpoint = ""
    if server_url:
        discovered = discover_auth_config(server_url)
        if discovered.get("issuer_url") and issuer_url == DEFAULT_ISSUER_URL:
            issuer_url = discovered["issuer_url"]
        if discovered.get("client_id") and client_id == DEFAULT_CLIENT_ID:
            client_id = discovered["client_id"]
        if discovered.get("token_proxy") and not token_proxy_url:
            token_proxy_url = discovered["token_proxy"]
        if discovered.get("authorization_endpoint"):
            authorization_endpoint = discovered["authorization_endpoint"]

    if not issuer_url:
        raise CLIError("--issuer cannot be empty")
    if not client_id:
        raise CLIError("--client-id cannot be empty")

    client_secret = (args.client_secret or "").strip()
    username = (args.username or "").strip()
    flow = (args.flow or "auto").strip().lower()
    if flow in ("", "auto"):
        if client_secret and not username:
            flow = "client-credentials"
        elif username:
            flow = "password"
        else:
            flow = "browser"

    if flow == "browser":
        token = login_browser_pkce(
            issuer_url,
            client_id,
            client_secret,
            args.scopes,
            args.port,
            args.no_browser,
            args.timeout,
            stderr,
            token_proxy_url=token_proxy_url,
            authorization_endpoint=authorization_endpoint,
        )
    elif flow == "device":
        token = login_device_code(
            issuer_url, client_id, client_secret, args.scopes, args.timeout, stderr
        )
    elif flow == "client-credentials":
        if not client_secret:
            raise CLIError(
                "--client-secret (or TRX_CLIENT_SECRET) is required for client-credentials flow"
            )
        endpoints = discover_oidc_endpoints(issuer_url)
        form = {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
        }
        if args.scopes.strip():
            form["scope"] = args.scopes.strip()
        res, _, err = post_token_form(endpoints["token_endpoint"], form)
        if err:
            raise CLIError(err)
        token = str(res["access_token"])
    elif flow == "password":
        if not username:
            raise CLIError("--username (or TRX_USERNAME) is required for password flow")
        pw = os.environ.get("TRX_PASSWORD", "")
        if args.password_stdin:
            pw = stdin.read().rstrip("\r\n")
        if not pw:
            raise CLIError("password required via --password-stdin or TRX_PASSWORD")
        endpoints = discover_oidc_endpoints(issuer_url)
        form = {
            "grant_type": "password",
            "client_id": client_id,
            "username": username,
            "password": pw,
        }
        if client_secret:
            form["client_secret"] = client_secret
        if args.scopes.strip():
            form["scope"] = args.scopes.strip()
        res, _, err = post_token_form(endpoints["token_endpoint"], form)
        if err:
            raise CLIError(err)
        token = str(res["access_token"])
    else:
        raise CLIError(
            f"unsupported --flow {flow!r} (expected auto, browser, device, client-credentials, or password)"
        )

    dest = resolve_write_token_path(args.token_file)
    write_token_file(dest, token)

    try:
        info = decode_token_info(token, str(dest))
    except CLIError:
        print(f"Logged in. Token saved to {dest}", file=stdout)
        return

    if not info.get("email") and info.get("kind") != "service_account":
        print(
            'warning: token has no "email" claim; TRX defaults AUTH_USER_CLAIM=email '
            "and will reject human tokens without an email claim",
            file=stderr,
        )
    print(json.dumps(info, indent=2), file=stdout)


def cmd_whoami(_args: argparse.Namespace, stdout: TextIO) -> None:
    token, source = load_active_token()
    if not token:
        raise CLIError(
            "not authenticated (no TRX_TOKEN_FILE, TRX_CLIENT_ID+TRX_CLIENT_SECRET, "
            'or ~/.config/trx/token); run "python3 cmd/pycli login"'
        )
    info = decode_token_info(token, source)
    print(json.dumps(info, indent=2), file=stdout)
    if info.get("expired"):
        raise CLIError(
            f'token expired at {info.get("expires_at")}; run "python3 cmd/pycli login"'
        )


def cmd_logout(args: argparse.Namespace, stdout: TextIO) -> None:
    path = resolve_write_token_path(args.token_file)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    print(f"Removed token file {path}", file=stdout)
