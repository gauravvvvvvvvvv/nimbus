"""Subscription login routes for Freefall (stdlib only, no cookie scraping).

Two mechanisms, extracted from Gaurav's Presynt repo and
Alishahryar1/free-claude-code (FCC), Dec 2026:

1. ChatGPT plan login (Presynt `apps/desktop/src/electron/openai-auth.ts`):
   OpenAI's dynamic agent-client registration. Authorize at
   https://auth.openai.com/api/accounts/authorize with
   client_id=dynamic_agent_client, agent_name_hint=Freefall,
   ext_agent_host_id=urn:uuid:<host>, PKCE S256, loopback redirect on an
   ephemeral 127.0.0.1 port, scope
   "openid profile email offline_access resource.invoke
   chatgpt.tokens.use.direct", resource=https://api.openai.com/v1.
   Callback returns a real registered client_id + code; exchange at
   https://auth.openai.com/api/accounts/oauth/token. The access token then
   calls the normal OpenAI API (GET /v1/models, Responses/chat) billed to
   the ChatGPT plan when scope chatgpt.tokens.use.direct was granted.
   Refresh: grant_type=refresh_token with the registered client_id.
   Returning users reuse their registered client_id + id_token_hint.
   FCC's alternative Codex flow (client app_EMoamEEZ73f0CkXaXp7hrann,
   auth.openai.com/oauth/authorize, localhost:1455/1457, device code at
   /api/accounts/deviceauth/*, backend chatgpt.com/backend-api/codex with
   ChatGPT-Account-ID header) is documented in DESIGN.md as fallback;
   Presynt's dynamic registration is preferred: it registers Freefall as
   itself instead of impersonating the Codex CLI.

2. Claude plan login (Claude Code OAuth, as documented by community
   references; FCC deliberately does NOT ship this):
   Authorize https://claude.ai/oauth/authorize, public client
   9d1c250a-e61b-44d9-88ed-5944d1962f5e, PKCE S256, redirect
   https://platform.claude.com/oauth/code/callback (page shows a code the
   user pastes back, format code#state), scope
   "org:create_api_key user:profile user:inference". Exchange JSON at
   https://platform.claude.com/v1/oauth/token with header
   anthropic-beta: oauth-2025-04-20. Access token calls
   POST https://api.anthropic.com/v1/messages with
   Authorization: Bearer + anthropic-beta: oauth-2025-04-20 (vision image
   blocks work the same as API-key auth). Refresh at the same token URL.

ToS reality (honest): Anthropic's docs say Claude Code OAuth is intended
exclusively for Claude Code / Claude.ai subscribers using Anthropic's own
apps; third-party use of subscription OAuth has drawn enforcement and
extra-usage billing changes. OpenAI's dynamic agent registration is the
route Presynt ships, but plan-token direct use is still governed by
OpenAI's terms for the account. Both can break or be revoked server-side
at any time; API keys remain the supported route. Tokens live in Windows
Credential Manager (providers.store_key), never in config/logs/chat.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable

# --- ChatGPT (Presynt dynamic agent client) ---
CHATGPT_AUTHORIZE = "https://auth.openai.com/api/accounts/authorize"
CHATGPT_TOKEN = "https://auth.openai.com/api/accounts/oauth/token"
CHATGPT_RESOURCE = "https://api.openai.com/v1"
CHATGPT_SCOPES = ("openid profile email offline_access resource.invoke "
                  "chatgpt.tokens.use.direct")
CHATGPT_MODELS_URL = "https://api.openai.com/v1/models"

# --- Claude (Claude Code OAuth) ---
CLAUDE_AUTHORIZE = "https://claude.ai/oauth/authorize"
CLAUDE_TOKEN = "https://platform.claude.com/v1/oauth/token"
CLAUDE_CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
CLAUDE_REDIRECT = "https://platform.claude.com/oauth/code/callback"
CLAUDE_SCOPES = "org:create_api_key user:profile user:inference"
CLAUDE_BETA = "oauth-2025-04-20"
CLAUDE_MESSAGES_URL = "https://api.anthropic.com/v1/messages"
CLAUDE_MODELS = (  # subscription OAuth has no public model-list endpoint
    "claude-sonnet-4-5", "claude-opus-4-5", "claude-haiku-4-5",
)


class LoginError(RuntimeError):
    pass


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def pkce() -> tuple[str, str]:
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


@dataclass
class Credential:
    provider: str                 # chatgpt | claude
    access_token: str
    refresh_token: str = ""
    expires_at: float = 0.0
    client_id: str = ""
    host_id: str = ""
    email: str = ""
    scopes: list[str] = field(default_factory=list)
    model: str = ""
    subject: str = ""

    def to_json(self) -> str:
        return json.dumps(self.__dict__)

    @classmethod
    def from_json(cls, raw: str) -> "Credential":
        return cls(**json.loads(raw))

    @property
    def fresh(self) -> bool:
        return self.expires_at > time.time() + 120


HttpPost = Callable[[str, bytes, dict[str, str]], dict[str, Any]]


def _post(url: str, body: bytes, headers: dict[str, str]) -> dict[str, Any]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except Exception as exc:  # never echo token material
        raise LoginError(f"token request to {urllib.parse.urlparse(url).host} failed") from exc


def _get_json(url: str, headers: dict[str, str]) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


# ---------------------------------------------------------------- ChatGPT
@dataclass
class ChatGPTLogin:
    """One in-flight login: open auth_url, loopback callback completes it."""
    auth_url: str
    redirect_uri: str
    verifier: str
    state: str
    host_id: str
    _server: HTTPServer | None = None
    _result: dict[str, str] = field(default_factory=dict)

    @classmethod
    def start(cls, saved: Credential | None = None,
              agent_name: str = "Freefall") -> "ChatGPTLogin":
        verifier, challenge = pkce()
        state, nonce = _b64url(secrets.token_bytes(32)), _b64url(secrets.token_bytes(32))
        host_id = (saved.host_id if saved and saved.host_id else str(uuid.uuid4()))
        login = cls("", "", verifier, state, host_id)
        result = login._result

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                url = urllib.parse.urlparse(self.path)
                if url.path != "/auth/callback":
                    self.send_response(404); self.end_headers(); return
                result.update(dict(urllib.parse.parse_qsl(url.query)))
                body = (b"<!doctype html><title>Freefall sign-in</title>"
                        b"<p>Completing Freefall sign-in. Return to Freefall.</p>")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers(); self.wfile.write(body)

            def log_message(self, *a):  # silence
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        login._server = server
        login.redirect_uri = f"http://127.0.0.1:{server.server_port}/auth/callback"
        returning = bool(saved and saved.client_id
                         and saved.client_id != "dynamic_agent_client")
        params = {
            "client_id": saved.client_id if returning else "dynamic_agent_client",
            "ext_agent_host_id": f"urn:uuid:{host_id}",
            "response_type": "code", "redirect_uri": login.redirect_uri,
            "scope": CHATGPT_SCOPES, "resource": CHATGPT_RESOURCE,
            "state": state, "nonce": nonce,
            "code_challenge_method": "S256", "code_challenge": challenge,
        }
        if returning:
            if saved.email:
                params["login_hint"] = saved.email
        else:
            params["agent_name_hint"] = agent_name
        login.auth_url = CHATGPT_AUTHORIZE + "?" + urllib.parse.urlencode(params)
        login._nonce = nonce
        login._expected_client = saved.client_id if returning else ""
        return login

    def wait(self, timeout: float = 300, post: HttpPost = _post,
             get: Callable[..., dict] = _get_json) -> Credential:
        assert self._server is not None
        deadline = time.monotonic() + timeout
        try:
            while not self._result:
                self._server.timeout = deadline - time.monotonic()
                if self._server.timeout <= 0:
                    raise LoginError("Sign-in expired. Try again.")
                self._server.handle_request()
        finally:
            self._server.server_close()
        q = self._result
        if q.get("state") != self.state:
            raise LoginError("OpenAI sign-in state verification failed")
        if q.get("error"):
            raise LoginError(f"OpenAI sign-in failed: {q['error']}")
        code, client_id = q.get("code"), q.get("client_id")
        if self._expected_client:
            if client_id and client_id != self._expected_client:
                raise LoginError("ChatGPT account changed during sign-in.")
            client_id = self._expected_client
        if not code or not client_id or client_id == "dynamic_agent_client":
            raise LoginError("OpenAI registration did not complete")
        tokens = post(CHATGPT_TOKEN, urllib.parse.urlencode({
            "grant_type": "authorization_code", "client_id": client_id,
            "code": code, "code_verifier": self.verifier,
            "redirect_uri": self.redirect_uri, "resource": CHATGPT_RESOURCE,
        }).encode(), {"Content-Type": "application/x-www-form-urlencoded"})
        import jwt
        try:
            token = tokens["id_token"]
            jwks = jwt.PyJWKClient("https://auth.openai.com/.well-known/jwks.json", timeout=15)
            claims = jwt.decode(token, jwks.get_signing_key_from_jwt(token).key,
                                algorithms=["RS256"], audience=client_id,
                                issuer="https://auth.openai.com",
                                options={"require": ["exp", "sub", "nonce"]})
            if not secrets.compare_digest(claims["nonce"], self._nonce):
                raise ValueError("nonce mismatch")
        except Exception as exc:
            raise LoginError("Could not verify the ChatGPT account. Please sign in again.") from exc
        cred = _chatgpt_credential(tokens, client_id, self.host_id, get)
        cred.email = claims.get("email", "")
        cred.subject = claims["sub"]
        return cred


def _chatgpt_credential(tokens: dict, client_id: str, host_id: str,
                        get: Callable[..., dict]) -> Credential:
    scopes = str(tokens.get("scope", "")).split()
    if "chatgpt.tokens.use.direct" not in scopes:
        raise LoginError("This ChatGPT account did not grant plan usage to Freefall")
    if not tokens.get("access_token") or not tokens.get("refresh_token"):
        raise LoginError("OpenAI did not return reusable credentials")
    models = get(CHATGPT_MODELS_URL,
                 {"Authorization": f"Bearer {tokens['access_token']}"})
    listed = [m.get("slug") or m.get("id") for m in models.get("models", models.get("data", []))
              if isinstance(m, dict) and m.get("visibility", "list") == "list"]
    model = next((m for m in listed if m), "")
    if not model:
        raise LoginError("No ChatGPT-plan model is available for this account")
    return Credential(
        provider="chatgpt", access_token=tokens["access_token"],
        refresh_token=tokens["refresh_token"], client_id=client_id,
        host_id=host_id, scopes=scopes, model=model,
        expires_at=time.time() + float(tokens.get("expires_in", 3600)))


def chatgpt_refresh(cred: Credential, post: HttpPost = _post,
                    get: Callable[..., dict] = _get_json) -> Credential:
    if cred.fresh:
        return cred
    tokens = post(CHATGPT_TOKEN, urllib.parse.urlencode({
        "grant_type": "refresh_token", "client_id": cred.client_id,
        "refresh_token": cred.refresh_token, "resource": CHATGPT_RESOURCE,
    }).encode(), {"Content-Type": "application/x-www-form-urlencoded"})
    merged = {**tokens, "refresh_token": tokens.get("refresh_token", cred.refresh_token),
              "scope": tokens.get("scope", " ".join(cred.scopes))}
    out = _chatgpt_credential(merged, cred.client_id, cred.host_id, get)
    out.email = cred.email
    out.subject = cred.subject
    return out


# ----------------------------------------------------------------- Claude
@dataclass
class ClaudeLogin:
    auth_url: str
    verifier: str
    state: str

    @classmethod
    def start(cls) -> "ClaudeLogin":
        verifier, challenge = pkce()
        state = _b64url(secrets.token_bytes(32))
        params = {
            "code": "true", "client_id": CLAUDE_CLIENT_ID,
            "response_type": "code", "redirect_uri": CLAUDE_REDIRECT,
            "scope": CLAUDE_SCOPES, "code_challenge": challenge,
            "code_challenge_method": "S256", "state": state,
        }
        return cls(CLAUDE_AUTHORIZE + "?" + urllib.parse.urlencode(params),
                   verifier, state)

    def complete(self, pasted: str, post: HttpPost = _post) -> Credential:
        """User pastes the code shown on the callback page (code#state)."""
        code, _, state = pasted.strip().partition("#")
        if not code or (state and state != self.state):
            raise LoginError("Claude sign-in code/state mismatch")
        tokens = post(CLAUDE_TOKEN, json.dumps({
            "grant_type": "authorization_code", "code": code,
            "state": self.state, "client_id": CLAUDE_CLIENT_ID,
            "redirect_uri": CLAUDE_REDIRECT, "code_verifier": self.verifier,
        }).encode(), {"Content-Type": "application/json",
                     "anthropic-beta": CLAUDE_BETA})
        return _claude_credential(tokens)


def _claude_credential(tokens: dict) -> Credential:
    if not tokens.get("access_token"):
        raise LoginError("Anthropic did not return an access token")
    account = tokens.get("account") or {}
    return Credential(
        provider="claude", access_token=tokens["access_token"],
        refresh_token=tokens.get("refresh_token", ""),
        client_id=CLAUDE_CLIENT_ID, email=account.get("email_address", ""),
        scopes=str(tokens.get("scope", "")).split(),
        model=CLAUDE_MODELS[0],
        expires_at=time.time() + float(tokens.get("expires_in", 3600)))


def claude_refresh(cred: Credential, post: HttpPost = _post) -> Credential:
    if cred.fresh:
        return cred
    tokens = post(CLAUDE_TOKEN, json.dumps({
        "grant_type": "refresh_token", "refresh_token": cred.refresh_token,
        "client_id": CLAUDE_CLIENT_ID,
    }).encode(), {"Content-Type": "application/json",
                 "anthropic-beta": CLAUDE_BETA})
    out = _claude_credential({**tokens,
                              "refresh_token": tokens.get("refresh_token", cred.refresh_token)})
    out.model = cred.model or out.model
    return out


def claude_headers(cred: Credential) -> dict[str, str]:
    """Headers for POST /v1/messages with subscription OAuth (vision ok)."""
    return {"Authorization": f"Bearer {cred.access_token}",
            "anthropic-version": "2023-06-01",
            "anthropic-beta": CLAUDE_BETA,
            "Content-Type": "application/json"}


# ------------------------------------------------------------ brain wiring
def brain_spec(cred: Credential, model: str = "") -> tuple[str, str, dict[str, str]]:
    """(config spec, base_url, env) for the brain process.

    ChatGPT login token speaks the OpenAI API, so the brain's
    Responses route carries it. Claude login token speaks
    Anthropic Messages with Bearer+beta; env names mirror providers.py.
    """
    if cred.provider == "chatgpt":
        return (f"openai:{model or cred.model}",
                CHATGPT_RESOURCE,
                {"OPENAI_API_KEY": cred.access_token})
    if cred.provider == "claude":
        return (f"anthropic:{model or cred.model}",
                "https://api.anthropic.com/v1",
                {"ANTHROPIC_AUTH_TOKEN": cred.access_token,
                 "ANTHROPIC_BETA": CLAUDE_BETA})
    raise LoginError(f"unknown login provider {cred.provider!r}")
