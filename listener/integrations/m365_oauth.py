"""OAuth 2.0 Authorization Code + PKCE (navegador) e guarda cifrada de tokens M365 (F6.18)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable, Sequence
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from ..platform.win32 import dpapi
from ..store import Store

AUTHORITY_BASE = "https://login.microsoftonline.com"
REFRESH_KEY = "m365.refresh_token"
_ADMIN_ERRORS = frozenset({"consent_required", "access_denied", "interaction_required"})


class M365OAuthError(RuntimeError):
    def __init__(self, message: str, *, admin_consent_required: bool = False, code: str = "") -> None:
        super().__init__(message)
        self.admin_consent_required = admin_consent_required
        self.code = code


def make_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def _is_admin_consent_error(err_code: str, desc: str, codes: Sequence[Any] = ()) -> bool:
    low_code = err_code.strip().lower()
    low_desc = desc.lower()
    if low_code in _ADMIN_ERRORS or 65001 in codes or "aadsts65001" in low_desc:
        return True
    return "admin" in low_desc and ("approval" in low_desc or "consent" in low_desc or "aprova" in low_desc)


def _parse_oauth_error(raw: bytes, status: int) -> M365OAuthError:
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return M365OAuthError(f"falha na autenticação Microsoft 365 (HTTP {status})")
    err = str(data.get("error") or "")
    desc = str(data.get("error_description") or "")
    codes = data.get("error_codes") if isinstance(data.get("error_codes"), list) else []
    if _is_admin_consent_error(err, desc, codes):
        return M365OAuthError(
            "O tenant Microsoft 365 exige aprovação da TI para esta permissão. Use o feed .ics ou JSON do Power Automate.",
            admin_consent_required=True,
            code=err or "AADSTS65001",
        )
    return M365OAuthError(f"autenticação Microsoft 365 recusada ({err or status})", code=err)


def build_authorize_url(
    client_id: str,
    tenant_id: str,
    redirect_uri: str,
    scopes: Sequence[str],
    state: str,
    code_challenge: str,
    *,
    authority_base: str = AUTHORITY_BASE,
) -> str:
    tenant = tenant_id.strip() or "organizations"
    query = urllib.parse.urlencode({
        "client_id": client_id.strip(),
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "response_mode": "query",
        "scope": " ".join(scopes),
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    })
    return f"{authority_base.rstrip('/')}/{urllib.parse.quote(tenant)}/oauth2/v2.0/authorize?{query}"


def _token_request(url: str, form: dict[str, str], *, timeout_s: float = 15.0) -> dict[str, Any]:
    body = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
            return dict(json.loads(resp.read().decode("utf-8")))
    except urllib.error.HTTPError as exc:
        raise _parse_oauth_error(exc.read(), exc.code) from exc


def exchange_code_for_tokens(
    client_id: str,
    tenant_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    *,
    authority_base: str = AUTHORITY_BASE,
) -> dict[str, Any]:
    tenant = tenant_id.strip() or "organizations"
    url = f"{authority_base.rstrip('/')}/{urllib.parse.quote(tenant)}/oauth2/v2.0/token"
    return _token_request(url, {
        "client_id": client_id.strip(),
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    })


def refresh_access_token(
    client_id: str,
    tenant_id: str,
    refresh_token: str,
    scopes: Sequence[str],
    *,
    authority_base: str = AUTHORITY_BASE,
) -> dict[str, Any]:
    tenant = tenant_id.strip() or "organizations"
    url = f"{authority_base.rstrip('/')}/{urllib.parse.quote(tenant)}/oauth2/v2.0/token"
    return _token_request(url, {
        "client_id": client_id.strip(),
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "scope": " ".join(scopes),
    })


def _make_callback_server(expected_state: str, done: threading.Event, result: dict[str, str]) -> ThreadingHTTPServer:
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path != "/callback":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            qs = urllib.parse.parse_qs(parsed.query)
            got_state = (qs.get("state") or [""])[0]
            if not got_state or not hmac.compare_digest(got_state, expected_state):
                self._send_html(HTTPStatus.BAD_REQUEST, "Estado OAuth inválido. Feche esta aba e tente novamente.")
                return
            result["code"] = (qs.get("code") or [""])[0]
            result["error"] = (qs.get("error") or [""])[0]
            result["error_description"] = (qs.get("error_description") or [""])[0]
            done.set()
            msg = "Conta conectada ao listener-meet. Você já pode fechar esta aba." if result["code"] else (
                "Autorização não concluída. Você já pode fechar esta aba e conferir o app."
            )
            self._send_html(HTTPStatus.OK, msg)

        def _send_html(self, status: HTTPStatus, msg: str) -> None:
            page = f"<!doctype html><meta charset='utf-8'><title>listener-meet</title><p>{html.escape(msg)}</p>".encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

    return ThreadingHTTPServer(("127.0.0.1", 0), _Handler)


def run_browser_oauth_flow(
    client_id: str,
    tenant_id: str,
    scopes: Sequence[str],
    *,
    timeout_s: float = 300.0,
    open_browser: Callable[[str], Any] = webbrowser.open,
    authority_base: str = AUTHORITY_BASE,
) -> dict[str, Any]:
    """Executa OAuth PKCE abrindo o navegador e aguardando callback local em 127.0.0.1."""
    if not client_id.strip():
        raise M365OAuthError("Informe o Client ID do aplicativo Microsoft 365 nas Configurações.")
    verifier, challenge = make_pkce_pair()
    state = secrets.token_urlsafe(24)
    done = threading.Event()
    result: dict[str, str] = {}
    server = _make_callback_server(state, done, result)
    port = int(server.server_address[1])
    redirect_uri = f"http://localhost:{port}/callback"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    thread.start()
    try:
        auth_url = build_authorize_url(
            client_id, tenant_id, redirect_uri, scopes, state, challenge, authority_base=authority_base
        )
        open_browser(auth_url)
        if not done.wait(timeout_s):
            raise M365OAuthError("Tempo esgotado aguardando o login no navegador.")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    if err := result.get("error"):
        desc = result.get("error_description", "")
        if _is_admin_consent_error(err, desc):
            raise M365OAuthError(
                "O tenant Microsoft 365 exige aprovação da TI para esta permissão. Use o feed .ics ou JSON do Power Automate.",
                admin_consent_required=True,
                code=err,
            )
        raise M365OAuthError(f"autorização Microsoft 365 cancelada ou recusada ({err})", code=err)
    code = result.get("code", "")
    if not code:
        raise M365OAuthError("código OAuth ausente no retorno do navegador")
    return exchange_code_for_tokens(client_id, tenant_id, code, redirect_uri, verifier, authority_base=authority_base)


def save_refresh_token(store: Store, refresh_token: str) -> bool:
    """Salva o refresh_token cifrado via DPAPI no Windows; fora do Windows retorna False (memória apenas)."""
    if not refresh_token:
        store.set_setting(REFRESH_KEY, "")
        return True
    if not dpapi.dpapi_available():
        store.set_setting(REFRESH_KEY, "")
        return False
    store.set_setting(REFRESH_KEY, dpapi.protect_text(refresh_token))
    return True


def load_refresh_token(store: Store) -> str:
    raw = store.get_setting(REFRESH_KEY)
    if not raw:
        return ""
    try:
        return dpapi.unprotect_text(raw)
    except ValueError:
        return ""


def clear_refresh_token(store: Store) -> None:
    store.set_setting(REFRESH_KEY, "")
