"""HTTP transport helpers with Bearer token auth and redirect protection."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

from .errors import CLIError, TOKEN_FILE_ENV


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects while carrying Bearer credentials so tokens never leak."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


def http_request(
    method: str,
    url: str,
    *,
    body: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    token: Optional[str] = None,
    timeout: float = 30.0,
) -> Tuple[int, str, bytes]:
    """Execute an HTTP request and return `(status_code, status_text, body_bytes)`."""
    hdrs = dict(headers or {})
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    opener = (
        urllib.request.build_opener(_NoRedirectHandler())
        if token
        else urllib.request.build_opener()
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, f"{resp.status} {resp.reason}", resp.read()
    except urllib.error.HTTPError as err:
        try:
            err_body = err.read()
        except Exception:
            err_body = b""
        return err.code, f"{err.code} {err.reason}", err_body
    except urllib.error.URLError as err:
        raise CLIError(f"failed to reach {url}: {err.reason}") from err


def check_success(status: int, status_text: str, body: bytes, active_token_file: str) -> bytes:
    """Return body for 2xx responses or raise a descriptive CLIError."""
    if 200 <= status <= 299:
        return body
    hint = ""
    if status == 401:
        if not active_token_file:
            hint = (
                f' (not authenticated: no token sent; run "python3 cmd/pycli login" '
                f"or set {TOKEN_FILE_ENV})"
            )
        else:
            hint = (
                f" (not authenticated: token in {active_token_file} was rejected; "
                f'it may have expired — run "python3 cmd/pycli login")'
            )
    elif status == 403:
        hint = " (authenticated, but not allowed to do this)"
    msg = body.decode("utf-8", errors="replace").strip()
    if msg:
        raise CLIError(f"request failed: {status_text}{hint}\n{msg}")
    raise CLIError(f"request failed: {status_text}{hint}")


def post_token_form(
    token_url: str,
    form: Dict[str, str],
    timeout: float = 30.0,
) -> Tuple[Dict[str, Any], int, Optional[str]]:
    """POST an application/x-www-form-urlencoded request to an OIDC token endpoint."""
    encoded = urllib.parse.urlencode(form).encode("utf-8")
    status, status_text, body = http_request(
        "POST",
        token_url,
        body=encoded,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=timeout,
    )
    parsed: Dict[str, Any] = {}
    try:
        obj = json.loads(body.decode("utf-8", errors="replace"))
        if isinstance(obj, dict):
            parsed = obj
    except json.JSONDecodeError:
        pass
    if 200 <= status <= 299 and parsed.get("access_token"):
        return parsed, status, None
    if parsed.get("error"):
        desc = parsed.get("error_description", "")
        return parsed, status, f"keycloak token error ({parsed['error']}): {desc}"
    return (
        parsed,
        status,
        f"keycloak token endpoint returned {status_text}: {body.decode('utf-8', errors='replace').strip()}",
    )


def post_token_json(
    token_url: str,
    payload: Dict[str, Any],
    timeout: float = 30.0,
) -> Tuple[Dict[str, Any], int, Optional[str]]:
    """POST a JSON body to an OIDC token proxy endpoint (e.g. adt-control /api/auth/token)."""
    encoded = json.dumps(payload).encode("utf-8")
    status, status_text, body = http_request(
        "POST",
        token_url,
        body=encoded,
        headers={"Content-Type": "application/json"},
        timeout=timeout,
    )
    parsed: Dict[str, Any] = {}
    try:
        obj = json.loads(body.decode("utf-8", errors="replace"))
        if isinstance(obj, dict):
            parsed = obj
    except json.JSONDecodeError:
        pass
    if 200 <= status <= 299 and parsed.get("access_token"):
        return parsed, status, None
    if parsed.get("error"):
        desc = parsed.get("error_description", "")
        return parsed, status, f"token proxy error ({parsed['error']}): {desc}"
    return (
        parsed,
        status,
        f"token proxy returned {status_text}: {body.decode('utf-8', errors='replace').strip()}",
    )
