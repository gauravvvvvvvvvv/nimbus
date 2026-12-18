"""Tests for providers.py: fake HTTP servers, no network, no real keys."""
import json
import threading
import tomllib
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import providers as P

SEEN = []  # (path, headers) the fake server received


def make_server(routes):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            SEEN.append((self.path, dict(self.headers)))
            for prefix, (code, body) in routes.items():
                if self.path.startswith(prefix):
                    data = json.dumps(body).encode()
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
            self.send_response(404)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class FetchTests(unittest.TestCase):
    def setUp(self):
        SEEN.clear()
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.shutdown(); s.server_close()

    def serve(self, routes):
        srv, base = make_server(routes)
        self.servers.append(srv)
        return base

    def test_openai_compatible_bearer_and_capabilities(self):
        base = self.serve({"/v1/models": (200, {"data": [
            {"id": "gpt-vision-1", "architecture": {
                "input_modalities": ["text", "image"],
                "output_modalities": ["text"]},
             "supported_parameters": ["tools"], "context_length": 128000},
            {"id": "text-only", "architecture": {
                "input_modalities": ["text"], "output_modalities": ["text"]}},
            {"id": "text-embedding-3", "architecture": {
                "input_modalities": ["text"], "output_modalities": ["text"]}},
        ]})})
        models = P.fetch_models("openai-compatible", f"{base}/v1", "sk-test")
        self.assertEqual(SEEN[0][1].get("Authorization"), "Bearer sk-test")
        by_id = {m["id"]: m for m in models}
        self.assertTrue(by_id["gpt-vision-1"]["vision"])
        self.assertTrue(by_id["gpt-vision-1"]["tools"])
        self.assertEqual(by_id["gpt-vision-1"]["context"], 128000)
        self.assertFalse(by_id["text-only"]["vision"])
        # Vision filter keeps only screenshot-capable, non-embedding models.
        self.assertEqual([m["id"] for m in P.filter_models(models)],
                         ["gpt-vision-1"])

    def test_anthropic_headers_pagination_and_defaults(self):
        pages = {"/v1/models?limit=100&after_id=m1": (200, {
                     "data": [{"id": "claude-b", "display_name": "Claude B",
                               "max_input_tokens": 200000}],
                     "has_more": False}),
                 "/v1/models": (200, {
                     "data": [{"id": "m1", "display_name": "Claude A"}],
                     "has_more": True, "last_id": "m1"})}
        base = self.serve(pages)
        models = P.fetch_models("anthropic", f"{base}/v1", "sk-ant",
                                allow_custom_base=True)
        self.assertEqual([m["id"] for m in models], ["claude-b", "m1"])
        self.assertEqual(SEEN[0][1].get("X-Api-Key"), "sk-ant")
        self.assertEqual(SEEN[0][1].get("Anthropic-Version"), "2023-06-01")
        self.assertTrue(all(m["vision"] and m["tools"] for m in models))

    def test_gemini_header_not_query_and_filtering(self):
        base = self.serve({"/v1beta/models": (200, {"models": [
            {"name": "models/gemini-3-flash", "displayName": "Gemini Flash",
             "inputTokenLimit": 1000000,
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/text-embedding-004",
             "supportedGenerationMethods": ["embedContent"]},
        ]})})
        models = P.fetch_models("gemini", f"{base}/v1beta", "goog-key",
                                allow_custom_base=True)
        self.assertEqual(SEEN[0][1].get("X-Goog-Api-Key"), "goog-key")
        self.assertNotIn("goog-key", SEEN[0][0])  # never in the URL
        self.assertEqual([m["id"] for m in models], ["gemini-3-flash"])
        self.assertEqual(models[0]["context"], 1000000)

    def test_ollama_tags_at_root_and_vision_hints(self):
        base = self.serve({"/api/tags": (200, {"models": [
            {"name": "qwen3-vl:4b-instruct", "capabilities": ["vision", "tools"]},
            {"name": "llama3.1:8b"},
            {"name": "moondream:latest"},
        ]})})
        models = P.fetch_models("ollama", f"{base}/v1")  # /v1 stripped
        self.assertEqual(SEEN[0][0], "/api/tags")
        by_id = {m["id"]: m for m in models}
        self.assertTrue(by_id["qwen3-vl:4b-instruct"]["vision"])
        self.assertTrue(by_id["qwen3-vl:4b-instruct"]["tools"])
        self.assertFalse(by_id["llama3.1:8b"]["vision"])
        self.assertTrue(by_id["moondream:latest"]["vision"])  # name hint

    def test_lmstudio_vllm_shape(self):
        base = self.serve({"/v1/models": (200, {"data": [
            {"id": "qwen2.5-vl-7b", "max_model_len": 32768}]})})
        for vendor in ("lmstudio", "vllm"):
            models = P.fetch_models(vendor, f"{base}/v1")
            self.assertTrue(models[0]["vision"])  # -vl hint
            self.assertEqual(models[0]["context"], 32768)

    def test_key_refused_to_wrong_host(self):
        with self.assertRaises(P.ProviderError) as ctx:
            P.fetch_models("openai", "https://evil.example/v1", "sk-secret")
        self.assertNotIn("sk-secret", str(ctx.exception))

    def test_cleartext_and_credential_urls_refused(self):
        for bad in ("http://example.com/v1", "https://u:p@api.openai.com/v1",
                    "https://api.openai.com/v1?key=x"):
            with self.assertRaises(P.ProviderError):
                P.fetch_models("openai", bad, "sk-x", allow_custom_base=True)

    def test_http_error_sanitised(self):
        base = self.serve({"/v1/models": (401, {"error": "bad key sk-secret"})})
        with self.assertRaises(P.ProviderError) as ctx:
            P.fetch_models("openai-compatible", f"{base}/v1", "sk-secret")
        self.assertIn("401", str(ctx.exception))
        self.assertNotIn("sk-secret", str(ctx.exception))

    def test_static_routes_need_no_network(self):
        for vendor, mid in (("muse", "muse"), ("chatgpt", "default"),
                            ("codex", "default"), ("fake", "demo")):
            models = P.fetch_models(vendor)
            self.assertEqual(models[0]["id"], mid)
        self.assertEqual(SEEN, [])

    def test_aliases_and_unknown(self):
        self.assertEqual(P.get_provider("claude").vendor, "anthropic")
        self.assertEqual(P.get_provider("google").vendor, "gemini")
        with self.assertRaises(P.ProviderError):
            P.get_provider("nope")

    def test_no_provider_is_default_or_privileged(self):
        vendors = [p["vendor"] for p in P.list_providers()]
        self.assertIn("openrouter", vendors)  # present as a peer only
        for p in P.list_providers():
            self.assertNotIn("default", p)  # no preselected route


class ConfigTests(unittest.TestCase):
    def test_write_config_merges_and_never_writes_key(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "config.toml"
            path.write_text('fps = 4\nprovider = "openrouter:old"\n\n'
                            '[ollama]\nthink = true\n')
            P.write_config(path, "anthropic", "claude-sonnet-x")
            cfg = tomllib.loads(path.read_text())
            self.assertEqual(cfg["provider"], "anthropic:claude-sonnet-x")
            self.assertEqual(cfg["decider"], "local")  # no hosted decider
            self.assertEqual(cfg["fps"], 4)            # preserved
            self.assertTrue(cfg["ollama"]["think"])
            self.assertNotIn("sk-", path.read_text())

    def test_muse_and_custom_and_login_specs(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "config.toml"
            P.write_config(path, "muse", "")
            cfg = tomllib.loads(path.read_text())
            self.assertEqual(cfg["provider"], "openai-compatible:muse")
            self.assertEqual(cfg["base_urls"]["openai-compatible"],
                             "http://127.0.0.1:8795/v1")
            P.write_config(path, "openai-compatible", "my-model",
                           base_url="https://gw.example/v1",
                           key_env="MY_GATEWAY_KEY")
            cfg = tomllib.loads(path.read_text())
            self.assertEqual(cfg["provider"], "openai-compatible:my-model")
            self.assertEqual(cfg["base_urls"]["openai-compatible"],
                             "https://gw.example/v1")
            self.assertEqual(cfg["keys"]["openai-compatible"], "MY_GATEWAY_KEY")
            P.write_config(path, "chatgpt", "")
            cfg = tomllib.loads(path.read_text())
            self.assertEqual(cfg["provider"], "chatgpt:default")
            self.assertNotIn("base_urls", cfg)  # stale route base removed

    def test_brain_env_only_that_vendor(self):
        self.assertEqual(P.brain_env("anthropic", "k"),
                         {"ANTHROPIC_API_KEY": "k"})
        self.assertEqual(P.brain_env("muse", None), {})
        self.assertEqual(P.brain_env("ollama", None), {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
