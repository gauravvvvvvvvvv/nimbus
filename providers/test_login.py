"""Mock tests for subscription login routes. No real account, no network."""
import threading
import urllib.parse
import urllib.request

import login


def fake_chatgpt_post(url, body, headers):
    assert url == login.CHATGPT_TOKEN
    form = dict(urllib.parse.parse_qsl(body.decode()))
    assert form["resource"] == login.CHATGPT_RESOURCE
    if form["grant_type"] == "authorization_code":
        assert form["client_id"] == "registered-client-1"
        assert form["code"] == "code-1" and form["code_verifier"]
    else:
        assert form["grant_type"] == "refresh_token"
    return {"access_token": "at-1", "refresh_token": "rt-1",
            "expires_in": 3600, "scope": login.CHATGPT_SCOPES}


def fake_models(url, headers):
    assert headers["Authorization"] == "Bearer at-1"
    return {"models": [{"slug": "gpt-plan-1", "visibility": "list"},
                       {"slug": "hidden", "visibility": "hide"}]}


def test_chatgpt_login_loopback():
    flow = login.ChatGPTLogin.start()
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(flow.auth_url).query))
    assert q["client_id"] == "dynamic_agent_client"
    assert q["agent_name_hint"] == "Freefall"
    assert "chatgpt.tokens.use.direct" in q["scope"]
    assert q["code_challenge_method"] == "S256"
    cb = flow.redirect_uri + "?" + urllib.parse.urlencode(
        {"code": "code-1", "state": flow.state, "client_id": "registered-client-1"})
    t = threading.Thread(target=lambda: urllib.request.urlopen(cb).read())
    t.start()
    cred = flow.wait(timeout=10, post=fake_chatgpt_post, get=fake_models)
    t.join()
    assert cred.model == "gpt-plan-1" and cred.client_id == "registered-client-1"
    spec, base, env = login.brain_spec(cred)
    assert spec == "openai-compatible:gpt-plan-1" and base.endswith("/v1")
    assert env["OPENAI_COMPATIBLE_API_KEY"] == "at-1"
    # returning user reuses registered client
    flow2 = login.ChatGPTLogin.start(saved=cred)
    q2 = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(flow2.auth_url).query))
    assert q2["client_id"] == "registered-client-1" and "agent_name_hint" not in q2
    flow2._server.server_close()
    # refresh when expired
    cred.expires_at = 0
    out = login.chatgpt_refresh(cred, post=fake_chatgpt_post, get=fake_models)
    assert out.fresh


def test_claude_login_paste_code():
    flow = login.ClaudeLogin.start()
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(flow.auth_url).query))
    assert q["client_id"] == login.CLAUDE_CLIENT_ID
    assert q["redirect_uri"] == login.CLAUDE_REDIRECT
    assert "user:inference" in q["scope"]

    def post(url, body, headers):
        assert url == login.CLAUDE_TOKEN
        assert headers["anthropic-beta"] == login.CLAUDE_BETA
        import json
        payload = json.loads(body)
        assert payload["code"] == "claude-code-1"
        assert payload["code_verifier"] == flow.verifier
        return {"access_token": "sk-ant-oat01-x", "refresh_token": "sk-ant-ort01-y",
                "expires_in": 3600, "scope": login.CLAUDE_SCOPES,
                "account": {"email_address": "u@example.com"}}

    cred = flow.complete(f"claude-code-1#{flow.state}", post=post)
    assert cred.email == "u@example.com"
    spec, base, env = login.brain_spec(cred)
    assert spec.startswith("anthropic:") and env["ANTHROPIC_BETA"] == login.CLAUDE_BETA
    headers = login.claude_headers(cred)
    assert headers["Authorization"].startswith("Bearer sk-ant-oat01")
    try:
        flow.complete("x#wrong-state", post=post)
        raise AssertionError("state mismatch accepted")
    except login.LoginError:
        pass


def test_credential_roundtrip():
    c = login.Credential(provider="claude", access_token="a", model="m")
    assert login.Credential.from_json(c.to_json()).access_token == "a"


if __name__ == "__main__":
    test_chatgpt_login_loopback()
    test_claude_login_paste_code()
    test_credential_roundtrip()
    print("LOGIN TESTS OK")
