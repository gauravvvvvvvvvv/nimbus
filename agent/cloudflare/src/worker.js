// Freefall relay on Cloudflare Workers + Durable Objects.
// Same pairing protocol as ../relay.py: rooms by pairing code, one agent
// + one console, nothing flows before agent approval with scopes + TTL,
// expiry/revocation, size + rate limits. Relay stores no frames/keys;
// session state is ephemeral (DO memory + alarm for expiry).
// Hibernatable WebSockets: idle rooms cost ~nothing.

const KNOWN_SCOPES = new Set(["observe", "dry-run", "guide", "background", "drive", "planner"]);
const CONSOLE_SCOPE = { observe: "observe", status: "observe", planner_reply: "planner" };
const CODE_RE = /^[A-Za-z0-9_-]{8,128}$/;

function cfg(env) {
  return {
    pairingTimeout: +(env.RELAY_PAIRING_TIMEOUT || 60),
    maxTtl: +(env.RELAY_MAX_TTL || 28800),
    defaultTtl: +(env.RELAY_DEFAULT_TTL || 1800),
    maxConsoleBytes: +(env.RELAY_MAX_CONSOLE_BYTES || 65536),
    maxAgentBytes: +(env.RELAY_MAX_AGENT_BYTES || 4194304),
    consoleRate: +(env.RELAY_CONSOLE_RATE || 120),
    agentRate: +(env.RELAY_AGENT_RATE || 1200),
  };
}

class RateLimiter {
  constructor(perMinute) {
    this.rate = perMinute / 60;
    this.capacity = Math.max(5, perMinute / 4);
    this.tokens = this.capacity;
    this.updated = Date.now();
    this.violations = 0;
  }
  allow() {
    const now = Date.now();
    this.tokens = Math.min(this.capacity,
      this.tokens + ((now - this.updated) / 1000) * this.rate);
    this.updated = now;
    if (this.tokens >= 1) { this.tokens -= 1; return true; }
    this.violations += 1;
    return false;
  }
}

const cleanScopes = (raw) =>
  new Set(Array.isArray(raw) ? raw.filter((s) => KNOWN_SCOPES.has(s)) : []);
const hex = (n) => [...crypto.getRandomValues(new Uint8Array(n))]
  .map((b) => b.toString(16).padStart(2, "0")).join("");
// Sign in with Muse helpers. Room name = sha256(normalized login code);
// relay stores only hashes of the code and of the session token.
const sha256Hex = async (text) => {
  const d = await crypto.subtle.digest("SHA-256",
    new TextEncoder().encode(text));
  return [...new Uint8Array(d)].map((b) =>
    b.toString(16).padStart(2, "0")).join("");
};
const normalizeLoginCode = (c) =>
  (c || "").replace(/[^A-Za-z0-9]/g, "").toUpperCase();
const tokenUrlSafe = (n) => btoa(String.fromCharCode(
  ...crypto.getRandomValues(new Uint8Array(n))))
  .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

export class RelayRoom {
  constructor(state, env) {
    this.state = state;
    this.env = env;
    this.cfg = cfg(env);
    this.agent = null;      // ws
    this.pending = null;    // {ws, requestId, meta, requestedScopes, timer}
    this.session = null;    // {ws, sessionId, scopes, expiresAt}
    this.login = null;      // {hash, expiresAt, consumed, attempts, timer}
    this.token = null;      // {hash, scopes, expiresAt, sessionId}
    this.limiters = new WeakMap();
    // Hibernation: DO memory is wiped while hibernatable sockets live.
    // Token/login/session metadata MUST persist in DO storage or a
    // resumed console gets token_invalid and the agent looks offline.
    this.ready = state.blockConcurrencyWhile(async () => {
      const saved = await state.storage.get(["token", "login", "sessionMeta"]);
      this.token = saved.get("token") || null;
      this.login = saved.get("login") || null;
      this.sessionMeta = saved.get("sessionMeta") || null;
      this.restoreSockets();
    });
  }

  log(...a) { console.log(new Date().toISOString(), ...a); }
  async persist() {
    await this.state.storage.put({
      token: this.token,
      login: this.login ? { ...this.login, timer: undefined } : null,
      sessionMeta: this.session ? {
        sessionId: this.session.sessionId,
        scopes: [...this.session.scopes],
        expiresAt: this.session.expiresAt,
        ttlSeconds: this.session.ttlSeconds } : null,
    });
  }
  restoreSockets() {
    for (const ws of this.state.getWebSockets()) {
      const att = ws.deserializeAttachment() || {};
      if (att.role === "agent") this.agent = ws;
      if (att.role === "console" && this.sessionMeta &&
          att.sessionId === this.sessionMeta.sessionId) {
        this.session = { ws, sessionId: this.sessionMeta.sessionId,
          scopes: new Set(this.sessionMeta.scopes),
          expiresAt: this.sessionMeta.expiresAt,
          ttlSeconds: this.sessionMeta.ttlSeconds };
      }
    }
    this.log("restore agent=", !!this.agent, "session=", !!this.session,
             "token=", !!this.token);
  }

  send(ws, obj) { try { ws.send(JSON.stringify(obj)); } catch {} }
  closeQuietly(ws, code = 1000, reason = "") {
    try { ws.close(code, reason.slice(0, 120)); } catch {}
  }

  async fetch(request) {
    if (request.headers.get("Upgrade") !== "websocket")
      return new Response("websocket required", { status: 426 });
    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);
    this.state.acceptWebSocket(server);
    server.serializeAttachment({ stage: "hello" });
    // Hello must arrive promptly; alarm sweep closes stale hellos.
    server._helloDeadline = Date.now() + 10000;
    return new Response(null, { status: 101, webSocket: client });
  }

  async alarm() {
    // Session expiry (also checked inline on every message).
    await this.ready;
    if (this.session && Date.now() >= this.session.expiresAt * 1000)
      await this.endSession("session_expired");
    else if (this.token && Date.now() / 1000 >= this.token.expiresAt) {
      this.token = null; await this.persist();
    }
  }

  async endSession(event, reason = "", clearToken = true) {
    const session = this.session;
    this.session = null;
    // Token survives disconnects; only revoke/expiry clears it.
    if (clearToken) this.token = null;
    this.log("endSession", event, reason, "clearToken=", clearToken);
    await this.persist();
    if (!session) return;
    const msg = { type: event, session_id: session.sessionId, reason };
    this.send(session.ws, msg);
    if (this.agent) this.send(this.agent, msg);
    this.closeQuietly(session.ws, 1000, event);
  }

  forwardPairingRequest() {
    const p = this.pending;
    if (!p || !this.agent) return;
    this.send(this.agent, {
      type: "pairing_request", request_id: p.requestId,
      console_id: p.meta.console_id, label: p.meta.label,
      requested_scopes: [...p.requestedScopes].sort(),
      pubkey: p.meta.pubkey, fingerprint: p.meta.fingerprint,
      expires_in: this.cfg.pairingTimeout,
      kind: p.kind || "pairing",
    });
  }

  async handleDecision(msg) {
    const pending = this.pending;
    if (!pending || msg.request_id !== pending.requestId) {
      this.send(this.agent, { type: "error", error: "no_such_pairing_request" });
      return;
    }
    this.pending = null;
    clearTimeout(pending.timer);
    if (!msg.approve) {
      if (pending.kind === "login" && this.login) {
        this.login.consumed = true;  // owner said no: burn code
        clearTimeout(this.login.timer);
      }
      this.send(pending.ws, { type: "pairing_denied",
        request_id: pending.requestId, reason: msg.reason || "" });
      this.closeQuietly(pending.ws, 1000, "pairing denied");
      return;
    }
    const scopes = new Set([...cleanScopes(msg.scopes)]
      .filter((s) => pending.requestedScopes.has(s)));
    const ttl = Math.max(1, Math.min(+(msg.ttl_seconds || this.cfg.defaultTtl),
                                     this.cfg.maxTtl));
    this.session = {
      ws: pending.ws, sessionId: hex(8), scopes,
      expiresAt: Date.now() / 1000 + ttl, ttlSeconds: ttl,
    };
    await this.state.storage.setAlarm(this.session.expiresAt * 1000);
    const base = { session_id: this.session.sessionId,
      scopes: [...scopes].sort(), expires_at: this.session.expiresAt,
      ttl_seconds: ttl };
    const paired = { type: "paired", ...base,
      agent_pubkey: msg.agent_pubkey,
      agent_fingerprint: msg.agent_fingerprint };
    if (pending.kind === "login") {
      if (this.login) {
        this.login.consumed = true;  // single-use
        clearTimeout(this.login.timer);
      }
      const token = tokenUrlSafe(32);
      this.token = { hash: await sha256Hex(token), scopes,
        expiresAt: this.session.expiresAt,
        sessionId: this.session.sessionId };
      paired.session_token = token;
      paired.token_expires_at = this.session.expiresAt;
      paired.room = pending.code;
    }
    pending.ws.serializeAttachment({ stage: "joined", role: "console",
      code: pending.code, sessionId: this.session.sessionId });
    await this.persist();
    this.send(pending.ws, paired);
    this.send(this.agent, { type: "session_started", ...base,
      via: pending.kind || "pairing" });
  }

  registerLoginCode(hello) {
    const h = hello.login_code_hash || "";
    if (!/^[0-9a-f]{64}$/.test(h) || this.session || this.token) return false;
    if (this.login && this.login.hash === h && this.login.consumed)
      return false;  // never resurrect a burned code on reconnect
    const ttl = Math.max(30, Math.min(+(hello.login_expires_in || 600), 900));
    if (this.login) clearTimeout(this.login.timer);
    this.login = { hash: h, expiresAt: Date.now() / 1000 + ttl,
      consumed: false, attempts: 0, timer: null };
    this.persist().catch(() => {});
    this.login.timer = setTimeout(() => {
      if (!this.login || this.login.hash !== h || this.login.consumed) return;
      this.login.consumed = true;
      if (this.agent) this.send(this.agent, { type: "login_code_expired" });
    }, ttl * 1000);
    return true;
  }

  consoleAllowed(ws, msg) {
    const s = this.session;
    if (!s || s.ws !== ws) return "not_paired";
    if (Date.now() / 1000 >= s.expiresAt) return "session_expired";
    const t = msg.type;
    if (["stop", "ping", "leave", "e2e"].includes(t)) return null;
    if (t === "task") {
      const mode = msg.mode || "dry-run";
      if (!KNOWN_SCOPES.has(mode)) return "bad_mode";
      return s.scopes.has(mode) ? null : "scope_denied";
    }
    const need = CONSOLE_SCOPE[t];
    if (!need) return "unknown_type";
    return s.scopes.has(need) ? null : "scope_denied";
  }

  async webSocketMessage(ws, raw) {
    await this.ready; if (!this.agent || !this.session) this.restoreSockets();
    const att = ws.deserializeAttachment() || {};
    if (att.stage === "hello") return this.handleHello(ws, raw);
    const role = att.role;
    const limit = role === "agent" ? this.cfg.maxAgentBytes
                                   : this.cfg.maxConsoleBytes;
    if (raw.length > limit) {
      this.send(ws, { type: "error", error: "message_too_large", limit });
      return this.closeQuietly(ws, 1009, "message too large");
    }
    let limiter = this.limiters.get(ws);
    if (!limiter) {
      limiter = new RateLimiter(role === "agent" ? this.cfg.agentRate
                                                 : this.cfg.consoleRate);
      this.limiters.set(ws, limiter);
    }
    if (!limiter.allow()) {
      this.send(ws, { type: "error", error: "rate_limited" });
      if (limiter.violations >= 3) this.closeQuietly(ws, 1008, "rate limit");
      return;
    }
    let msg;
    try { msg = JSON.parse(raw); } catch {
      return this.send(ws, { type: "error", error: "bad_json" });
    }
    if (role === "agent") {
      if (msg.type === "pairing_decision") return this.handleDecision(msg);
      if (msg.type === "login_code_register") {
        const ok = this.registerLoginCode(msg);
        return this.send(ws, { type: "login_code_registered", ok,
          expires_at: ok && this.login ? this.login.expiresAt : null });
      }
      if (msg.type === "revoke_session")
        return this.endSession("session_revoked", msg.reason || "revoked by agent");
      if (msg.type === "ping") return this.send(ws, { type: "pong" });
      const s = this.session;
      if (!s || Date.now() / 1000 >= s.expiresAt)
        return this.send(ws, { type: "error", error: "no_active_session" });
      return this.send(s.ws, msg);
    }
    // console
    if (msg.type === "leave") {
      await this.endSession("session_revoked", "console left", false);
      return this.closeQuietly(ws);
    }
    if (msg.type === "revoke_token") {
      await this.endSession("session_revoked", "token revoked by console");
      return this.closeQuietly(ws);
    }
    if (msg.type === "ping") return this.send(ws, { type: "pong" });
    const err = this.consoleAllowed(ws, msg);
    if (err) {
      this.send(ws, { type: "error", error: err, mode: msg.mode });
      if (err === "session_expired") await this.endSession("session_expired");
      return;
    }
    if (!this.agent)
      return this.send(ws, { type: "error", error: "agent_offline" });
    this.send(this.agent, msg);
  }

  async handleHello(ws, raw) {
    await this.ready; this.restoreSockets();
    let hello;
    try { hello = JSON.parse(raw); } catch { hello = {}; }
    const { code, role } = hello;
    // Room is chosen by ?room=CODE on the upgrade URL; hello code must match.
    if (!["agent", "console"].includes(role) || !CODE_RE.test(code || "")) {
      this.send(ws, { type: "error", error: "bad_hello" });
      return this.closeQuietly(ws, 1008, "bad_hello");
    }
    ws.serializeAttachment({ stage: "joined", role, code });
    if (role === "agent") {
      if (this.agent && this.agent !== ws) {
        this.log("replacing stale agent socket");
        this.closeQuietly(this.agent, 1000, "replaced by reconnect");
      }
      this.agent = ws;
      this.send(ws, { type: "joined", role,
        pairing_timeout: this.cfg.pairingTimeout, max_ttl: this.cfg.maxTtl });
      if (hello.login_code_hash) {
        const ok = this.registerLoginCode(hello);
        this.send(ws, { type: "login_code_registered", ok,
          expires_at: ok && this.login ? this.login.expiresAt : null });
      }
      this.forwardPairingRequest();
      return;
    }
    if (hello.session_token) {
      const tok = this.token;
      if (!tok || Date.now() / 1000 >= tok.expiresAt ||
          (await sha256Hex(hello.session_token)) !== tok.hash) {
        this.send(ws, { type: "error", error: "token_invalid" });
        return this.closeQuietly(ws, 1008, "token invalid");
      }
      if (this.session && this.session.ws !== ws) {
        this.log("token resume replacing stale console socket");
        this.closeQuietly(this.session.ws, 1000, "resumed elsewhere");
        this.session = null;
      }
      ws.serializeAttachment({ stage: "joined", role: "console",
        code, sessionId: tok.sessionId });
      this.session = { ws, sessionId: tok.sessionId, scopes: tok.scopes,
        expiresAt: tok.expiresAt,
        ttlSeconds: Math.floor(tok.expiresAt - Date.now() / 1000) };
      await this.state.storage.setAlarm(tok.expiresAt * 1000);
      await this.persist();
      const base = { session_id: tok.sessionId,
        scopes: [...tok.scopes].sort(), expires_at: tok.expiresAt,
        ttl_seconds: this.session.ttlSeconds };
      this.send(ws, { type: "paired", resumed: true, room: code, ...base });
      if (this.agent) this.send(this.agent,
        { type: "session_started", via: "token", ...base });
      return;
    }
    let kind = "pairing";
    if (hello.login_code) {
      kind = "login";
      const given = await sha256Hex(normalizeLoginCode(hello.login_code));
      const login = this.login;
      let err = null;
      if (!login) err = "login_code_invalid";
      else if (login.consumed) err = "login_code_consumed";
      else if (Date.now() / 1000 >= login.expiresAt)
        err = "login_code_expired";
      else if (given !== login.hash) {
        if (++login.attempts >= 5) {
          login.consumed = true;
          if (this.agent) this.send(this.agent,
            { type: "login_code_burned" });
        }
        err = "login_code_invalid";
      }
      if (err) {
        this.send(ws, { type: "error", error: err });
        return this.closeQuietly(ws, 1008, err);
      }
    }
    if (this.session) {
      this.send(ws, { type: "error", error: "console_already_active" });
      return this.closeQuietly(ws, 1000, "console already active");
    }
    if (this.pending) {
      this.send(ws, { type: "error", error: "pairing_already_pending" });
      return this.closeQuietly(ws, 1000, "pairing already pending");
    }
    const requested = cleanScopes(hello.requested_scopes);
    const scopes = requested.size ? requested
      : new Set(["observe", "dry-run", "guide", "planner"]);
    const requestId = hex(8);
    const timer = setTimeout(() => {
      if (this.pending?.requestId !== requestId) return;
      const p = this.pending; this.pending = null;
      this.send(p.ws, { type: "pairing_timeout", request_id: requestId });
      if (this.agent) this.send(this.agent,
        { type: "pairing_timeout", request_id: requestId });
      this.closeQuietly(p.ws, 1000, "pairing timed out");
    }, this.cfg.pairingTimeout * 1000);
    this.pending = { ws, requestId, meta: hello, requestedScopes: scopes,
      timer, kind, code };
    this.log("pairing_pending agent_online=", !!this.agent, "kind=", kind);
    this.send(ws, { type: "pairing_pending", request_id: requestId,
      requested_scopes: [...scopes].sort(),
      agent_online: !!this.agent, expires_in: this.cfg.pairingTimeout });
    this.forwardPairingRequest();
  }

  async webSocketClose(ws) {
    await this.ready;
    const att = ws.deserializeAttachment() || {};
    if (att.role === "agent" && this.agent === ws) {
      this.agent = null;
      await this.endSession("session_revoked", "agent offline", false);
      if (this.pending) {
        const p = this.pending; this.pending = null;
        clearTimeout(p.timer);
        this.send(p.ws, { type: "pairing_denied", reason: "agent offline" });
        this.closeQuietly(p.ws, 1000, "agent offline");
      }
    } else if (att.role === "console") {
      if (this.pending?.ws === ws) {
        clearTimeout(this.pending.timer);
        this.pending = null;
      }
      if (this.session?.ws === ws)
        await this.endSession("session_revoked", "console disconnected",
                              false);
    }
  }

  webSocketError(ws) { this.webSocketClose(ws); }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/health")
      return Response.json({ ok: true, service: "freefall-relay" });
    const code = url.searchParams.get("room") || "";
    if (!CODE_RE.test(code))
      return new Response("bad room code", { status: 400 });
    // One Durable Object per pairing-code room.
    const id = env.RELAY_ROOM.idFromName(code);
    return env.RELAY_ROOM.get(id).fetch(request);
  },
};
