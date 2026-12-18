# Provider-agnostic model layer — Freefall Windows

Rule from Gaurav: nothing OpenRouter-specific. Models are fetched from
whatever route the user chooses: any API key, any official browser
login, a local model, a custom endpoint, or Muse as planner with no key.
No provider is preselected and no provider's key, endpoint or model
catalog is baked in as a default. (Upstream's brain default is an
OpenRouter spec and its catalog only covers OpenRouter/Vercel; the
Windows layer deliberately does not inherit either. OpenRouter and
Vercel remain available as ordinary peers.)

Code: `providers.py` (stdlib only), tests in `test_providers.py`.

## Alignment with the upstream brain

Everything writes what the brain already understands:

- Spec format `vendor:model` (`config.split_spec`), vendor aliases
  `claude→anthropic`, `google→gemini`, `codex→chatgpt`
  (`providers/__init__.py` VENDORS).
- Default base URLs and key env var names copied from
  `config.DEFAULT_BASE_URLS` / `DEFAULT_KEY_ENVS`, e.g. Anthropic reads
  `ANTHROPIC_API_KEY`, Gemini `GEMINI_API_KEY`, Ollama `OLLAMA_API_KEY`.
- Normalised model shape `{id, name, vision, tools, context}`, the same
  as `catalog.Model`, so shell/console UI code is shared.
- Vision name hints for local models from `first_model.VISION_HINTS`.
- Base URL safety mirrors `config.check_base_url`: https anywhere, http
  only to loopback, no credentials or query in the URL. Redirects are
  refused so a key header can never be forwarded to another host.
- Config is the brain's `~/.config/freefall/config.toml`: `provider`,
  `decider`, `[base_urls]`, `[keys]` (env var *names* only).

## Registry

`REGISTRY` in `providers.py`, presentation order only:

| Route | Kind | Key | Model list |
|---|---|---|---|
| Muse planner | muse | none | static `muse` |
| ChatGPT plan | login | none (Codex login) | static `default` |
| OpenAI | openai_compatible | `OPENAI_API_KEY` | `GET /v1/models` |
| Anthropic | anthropic | `ANTHROPIC_API_KEY` | `GET /v1/models` |
| Google Gemini | gemini | `GEMINI_API_KEY` | `GET /v1beta/models` |
| DeepSeek | openai_compatible | `DEEPSEEK_API_KEY` | `GET /models` |
| OpenRouter | openai_compatible | `OPENROUTER_API_KEY` | `GET /api/v1/models` |
| Vercel AI Gateway | openai_compatible | `AI_GATEWAY_API_KEY` | `GET /v1/models` |
| Ollama | ollama | optional | `GET /api/tags` |
| LM Studio | openai_compatible | optional | `GET /v1/models` |
| vLLM | openai_compatible | optional | `GET /v1/models` |
| Custom endpoint | openai_compatible | optional | `GET {base}/models` |
| Demo | demo | none | static `demo` |

Adding a provider is one registry row if it speaks an existing kind;
a new wire format is one parser + one branch in `fetch_models`.

## Fetching models per type

`fetch_models(provider, base_url=None, api_key=None)`:

- **OpenAI-compatible** (OpenAI, DeepSeek, OpenRouter, Vercel, LM
  Studio, vLLM, custom): `GET {base}/models`, `Authorization: Bearer`.
  Parses `data[]`, `architecture.input_modalities`,
  `supported_parameters` (tools), `modalities`/`tags` (Vercel shape),
  `context_length`/`context_window`/`max_model_len`. This generalises
  upstream `catalog.py`, which only parsed the OpenRouter/Vercel shapes.
- **Anthropic**: `GET {base}/models?limit=100`, headers `x-api-key` +
  `anthropic-version: 2023-06-01`, follows `has_more`/`last_id`
  pagination (bounded). Parses `display_name`, `max_input_tokens`, and
  `capabilities` flags when present; otherwise current Claude chat
  models are assumed vision+tools.
- **Gemini**: `GET {base}/models?pageSize=100`, header `x-goog-api-key`
  (never `?key=` in the URL, URLs end up in logs), follows
  `nextPageToken`. Strips the `models/` prefix, keeps only
  `generateContent` models, context from `inputTokenLimit`.
- **Ollama**: brain base is `http://localhost:11434/v1`; the list lives
  at the root, so `/v1` is stripped and `GET /api/tags` is used.
  Vision from `capabilities` or name/family hints.
- **LM Studio / vLLM**: OpenAI-compatible list on loopback; context
  from `max_model_len` when reported.
- **Login / Muse / demo**: no endpoint exists, so a static one-entry
  list is returned and no network call is made.

Responses are size-capped (16 MB, as upstream catalog), time-bounded,
and errors carry only HTTP status + host — never the key, never a URL
with a query.

### Capability filtering

`filter_models(models, vision=True, tools=False, min_context=0)`.
Vision is required by default because the planner reads screenshots.
Tools defaults off: the brain's command-line grammar works without
native tool calls, so requiring tools would wrongly hide good local
vision models; routes that need tool calls (ChatGPT/Codex lane) can
require it. Embedding/whisper/tts/image-generation style ids are
always excluded. Where a list gives no capability data, vision falls
back to name hints (`-vl`, `llava`, `moondream`, …) and tools stays
false rather than guessed.

### Key-to-host pinning

A known hosted vendor's key is only sent to that vendor's own host.
Pointing e.g. the OpenAI route at another host with a key is refused
unless the caller passes `allow_custom_base=True` for a gateway the
user chose on purpose. The custom-endpoint route is user-chosen by
definition and is exempt, but still https-or-loopback only.

## Key storage: Windows Credential Manager

- One generic credential per vendor, target `Freefall/<vendor>`,
  persist local-machine (this user, this PC). `store_key` / `load_key`
  / `delete_key` in `providers.py` use `CredWriteW`/`CredReadW`/
  `CredDeleteW` via ctypes; Windows-only, untested on real Windows yet.
- Keys are entered in the shell's own password field, never in chat,
  never in config.toml, never in logs or error messages, and never
  sent anywhere except that provider's model-list and planner calls.
- The brain receives a key only through its child-process environment,
  under the env var name upstream config reads for that vendor
  (`brain_env()`), and only that vendor's key — the same isolation
  upstream's ChatGPT provider applies to Codex (trimmed environment).
- `[keys]` in config may rename which env var is read; it stores the
  name, never a value.

## Browser-login routes

Only official flows, and only where the provider actually offers one:

- **ChatGPT plan**: upstream's route. The user runs `codex login`
  (Sign in with ChatGPT) themselves; Freefall runs the signed-in Codex
  CLI locked down (no shell/apps/browser/MCP, read-only sandbox,
  ephemeral threads, one `freefall_commands` tool) and never reads,
  copies or forwards Codex credentials. Spec: `chatgpt:default`.
- **Anthropic / Google / others**: a consumer subscription login does
  not grant planner API access (upstream `accounts.py` notes the same
  for Claude Code). These routes use API keys. If a provider offers an
  official OAuth flow for API access, it can be added as a login route
  with tokens in Credential Manager.
- **Boundary, explicit**: no cookie scraping, no session-token reuse,
  no driving a provider's consumer web chat as a hidden API, no
  credential harvesting from browsers or other apps. If there is no
  official route, the honest options are an API key, a local model,
  or Muse as planner.

## Muse planner route (no key)

The relay prototype's `muse_agent.py` serves an OpenAI-compatible
planner endpoint on loopback; the brain sends screenshot + task, Muse
replies with command lines, they pass the same safety gate as any
provider. Config written by this layer:

```toml
provider = "openai-compatible:muse"
decider = "local"

[base_urls]
openai-compatible = "http://127.0.0.1:8795/v1"
```

`decider = "local"` is written by default on every route so choosing a
planner never silently adds a hosted safety-check service (upstream's
default decider is a hosted OpenAI model). The user can name a hosted
decider explicitly in settings.

## Demo and custom endpoint

- Demo is upstream `fake:demo`: scripted, offline, dry-run only, for
  first-run proof with nothing configured.
- Custom endpoint is any OpenAI-compatible server: user supplies base
  URL (https, or http on loopback / via tunnel), optional key, and the
  model list is fetched from `{base}/models` like any other route.
  Written as `openai-compatible:<model>` plus `[base_urls]`, with an
  optional `[keys]` env-var rename.

## Config writing

`write_config(path, provider, model, base_url=None, decider="local",
key_env=None)` merges into existing config.toml (other settings and
tables preserved), removes the previous route's base URL / key-env
mapping on a switch so stale gateways cannot receive traffic, writes
atomically, and never writes a key value.

## Gaps / next

- Credential Manager code is Windows-only and not yet run on Windows;
  verify store/load/delete on Gaurav's laptop and confirm the blob
  encoding round-trips.
- No caching of fetched lists yet (upstream catalog caches 24 h);
  add per-vendor cache under the data dir with fetch date shown.
- Capability data is only as good as each list; a "test this model"
  probe (one screenshot, one command line, safety-checked) should mark
  models verified, like upstream's tested-models list.
- Anthropic/Gemini vision+tools assumptions should be replaced by
  explicit capability fields as their list APIs expose them.
- Shell UI (provider picker, key field, model list with vision/tools
  badges) consumes `list_providers()` / `fetch_models()` /
  `filter_models()`; not built here.
- Live/realtime and STT/TTS provider choice reuse this registry later;
  this layer covers the planner only.

## Subscription login (2026-12-17)

Implemented in `login.py`, tests `test_login.py` (mocks, no real login).

- ChatGPT: Presynt's dynamic agent-client registration
  (auth.openai.com/api/accounts/authorize, client_id=dynamic_agent_client,
  agent_name_hint, ext_agent_host_id, PKCE, ephemeral loopback redirect,
  scope incl. chatgpt.tokens.use.direct, resource api.openai.com/v1).
  Callback returns registered client_id; token exchange + refresh at
  /api/accounts/oauth/token; plan models from GET api.openai.com/v1/models;
  brain route openai-compatible with the access token. FCC's Codex flow
  (app_EMoamEEZ73f0CkXaXp7hrann, localhost:1455/1457 or device code,
  chatgpt.com/backend-api/codex, ChatGPT-Account-ID) is the fallback.
- Claude: Claude Code OAuth PKCE (claude.ai/oauth/authorize, public client
  9d1c250a-..., paste-code callback, platform.claude.com/v1/oauth/token,
  anthropic-beta oauth-2025-04-20, Bearer on /v1/messages, vision ok).
  FCC deliberately ships no Claude subscription login; Anthropic terms
  restrict subscription OAuth to its own apps, so this route is ToS-grey
  and can break/be billed extra. API key remains supported route.
- Tokens in Windows Credential Manager via providers.store_key; shell
  buttons call agent /muse/login/* (agent endpoint wiring still owed in
  muse_agent.py; UI + login module + brain_spec are done).
