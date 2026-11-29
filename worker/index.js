/**
 * Discord OAuth + per-user collection API for the static relic planner.
 * Runs on Cloudflare Workers with a D1 (SQLite) binding named DB.
 *
 * Endpoints:
 *   GET/POST /api/collection
 *   GET /api/auth/login, /api/auth/callback, /api/auth/me
 *   POST /api/auth/logout
 *   OPTIONS /api/*
 */

const AUTHORIZE_URL = "https://discord.com/oauth2/authorize";
const TOKEN_URL = "https://discord.com/api/oauth2/token";
const USER_URL = "https://discord.com/api/users/@me";
const STATE_COOKIE = "relic_oauth_state";
const NEXT_COOKIE = "relic_oauth_next";
const SESSION_COOKIE = "relic_session";
const MAX_UNLOCKED = 17;
const DEFAULT_UNLOCKED = 17;
const OAUTH_STATE_TTL = 600;

function canonicalOrigin(value) {
  if (!value) return null;
  try {
    const url = new URL(String(value).trim());
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return null;
    return url.origin;
  } catch {
    return null;
  }
}

function allowedOrigins(env) {
  const values = [
    ...String(env.ALLOWED_ORIGINS || "").split(","),
    env.PUBLIC_ORIGIN,
  ];
  return [...new Set(values.map(canonicalOrigin).filter(Boolean))];
}

function publicOrigin(env) {
  return canonicalOrigin(env.PUBLIC_ORIGIN) || "https://zamsxs-relic-backend.workers.dev";
}

function validateNext(raw, env) {
  const candidate = String(raw || "").trim();
  if (candidate) {
    const relative = candidate.startsWith("/") && !candidate.startsWith("//")
      && !candidate.includes("\\") && !/^[a-z][a-z0-9+.-]*:/i.test(candidate);
    if (relative) return candidate;
    if (allowedOrigins(env).includes(canonicalOrigin(candidate))) return candidate;
  }
  return publicOrigin(env);
}

function corsHeaders(request, env) {
  const headers = { Vary: "Origin" };
  const origin = request.headers.get("Origin");
  if (origin && allowedOrigins(env).includes(canonicalOrigin(origin))) {
    headers["Access-Control-Allow-Origin"] = origin;
    headers["Access-Control-Allow-Credentials"] = "true";
  }
  return headers;
}

function jsonResponse(request, env, payload, status = 200, extra = {}) {
  const headers = {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    ...corsHeaders(request, env),
    ...extra,
  };
  return new Response(JSON.stringify(payload), { status, headers });
}

function redirectResponse(request, env, location, setCookies = []) {
  const headers = { Location: location, "Cache-Control": "no-store", ...corsHeaders(request, env) };
  const response = new Response(null, { status: 302, headers });
  for (const cookie of setCookies) response.headers.append("Set-Cookie", cookie);
  return response;
}

function makeCookie(env, name, value, maxAge, clear = false) {
  const secure = String(env.COOKIE_SECURE || "1") !== "0";
  const parts = [
    `${name}=${clear ? "" : encodeURIComponent(value)}`,
    "Path=/",
    `Max-Age=${clear ? 0 : maxAge}`,
    "HttpOnly",
    secure ? "Secure; SameSite=None" : "SameSite=Lax",
  ];
  return parts.join("; ");
}

function readCookies(request) {
  const result = {};
  for (const part of String(request.headers.get("Cookie") || "").split(";")) {
    const index = part.indexOf("=");
    if (index < 0) continue;
    const name = part.slice(0, index).trim();
    const raw = part.slice(index + 1).trim();
    try {
      result[name] = decodeURIComponent(raw);
    } catch {
      result[name] = raw;
    }
  }
  return result;
}

function normalizeOwned(raw) {
  const source = raw && typeof raw === "object" && raw.owned && typeof raw.owned === "object"
    ? raw.owned
    : raw;
  const result = {};
  if (!source || typeof source !== "object") return result;
  for (const [id, stars] of Object.entries(source)) {
    const value = Number(stars);
    result[String(id)] = Number.isFinite(value) ? Math.max(0, Math.min(6, Math.trunc(value))) : 0;
  }
  return result;
}

function normalizeUnlocked(raw) {
  const value = Number(raw);
  if (!Number.isFinite(value)) return DEFAULT_UNLOCKED;
  return Math.max(0, Math.min(MAX_UNLOCKED, Math.trunc(value)));
}

function sessionTtl(env) {
  const value = Number(env.SESSION_TTL_SECONDS);
  return Number.isFinite(value) && value > 0 ? Math.trunc(value) : 2592000;
}

function sessionToken(request) {
  // Browsers increasingly block third-party cookies. The OAuth callback also
  // returns the session token in the URL fragment, which the page sends as a
  // Bearer token. Accept both so login works across github.io and workers.dev.
  const authHeader = String(request.headers.get("Authorization") || "");
  const bearer = authHeader.startsWith("Bearer ") ? authHeader.slice(7).trim() : "";
  return bearer || readCookies(request)[SESSION_COOKIE] || null;
}

async function currentUser(request, env) {
  const token = sessionToken(request);
  if (!token) return null;
  const row = await env.DB.prepare(
    `SELECT s.expires_at, u.discord_id, u.username, u.display_name
       FROM sessions s JOIN users u ON u.discord_id = s.discord_id
      WHERE s.token = ?`
  ).bind(token).first();
  if (!row) return null;
  if (!row.expires_at || Date.parse(row.expires_at) <= Date.now()) {
    await env.DB.prepare("DELETE FROM sessions WHERE token = ?").bind(token).run();
    return null;
  }
  return {
    id: row.discord_id,
    username: row.username,
    display_name: row.display_name,
  };
}

function collectionPayload(owned, exists, updatedAt, unlocked, user) {
  return {
    owned,
    exists,
    updated_at: updatedAt || null,
    file: "collection.json",
    scope: user ? "account" : "local",
    user: user || null,
    unlocked,
  };
}

async function readCollection(env, user) {
  if (!user) return collectionPayload({}, false, null, DEFAULT_UNLOCKED, null);
  const row = await env.DB.prepare(
    "SELECT owned, unlocked, updated_at FROM collections WHERE discord_id = ?"
  ).bind(user.id).first();
  let owned = {};
  if (row && row.owned) {
    try {
      owned = normalizeOwned(JSON.parse(row.owned));
    } catch {
      owned = {};
    }
  }
  return collectionPayload(
    owned,
    Boolean(row),
    row ? row.updated_at : null,
    row ? normalizeUnlocked(row.unlocked) : DEFAULT_UNLOCKED,
    user,
  );
}

async function writeCollection(env, user, raw) {
  const owned = normalizeOwned(raw);
  const unlocked = normalizeUnlocked(raw && raw.unlocked);
  if (!user) return collectionPayload(owned, false, null, unlocked, null);
  const updatedAt = new Date().toISOString();
  await env.DB.prepare(
    `INSERT INTO collections (discord_id, owned, unlocked, updated_at)
     VALUES (?, ?, ?, ?)
     ON CONFLICT(discord_id) DO UPDATE SET
       owned = excluded.owned,
       unlocked = excluded.unlocked,
       updated_at = excluded.updated_at`
  ).bind(user.id, JSON.stringify(owned), unlocked, updatedAt).run();
  return collectionPayload(owned, true, updatedAt, unlocked, user);
}

function authConfigured(env) {
  return Boolean(env.DISCORD_CLIENT_ID && env.DISCORD_CLIENT_SECRET && env.DISCORD_REDIRECT_URI);
}

function requirePost(request, env) {
  if (request.headers.get("X-Requested-With") !== "RelicApp") {
    return jsonResponse(request, env, { error: "Missing X-Requested-With header" }, 403);
  }
  return null;
}

async function handleLogin(request, env, url) {
  if (!authConfigured(env)) {
    return jsonResponse(
      request,
      env,
      { error: "Discord login is disabled: set DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET and DISCORD_REDIRECT_URI." },
      503,
    );
  }
  const state = crypto.randomUUID() + crypto.randomUUID().replaceAll("-", "");
  const target = validateNext(url.searchParams.get("next"), env);
  const query = new URLSearchParams({
    client_id: env.DISCORD_CLIENT_ID,
    redirect_uri: env.DISCORD_REDIRECT_URI,
    response_type: "code",
    scope: "identify",
    state,
  });
  return redirectResponse(
    request,
    env,
    `${AUTHORIZE_URL}?${query.toString()}`,
    [
      makeCookie(env, STATE_COOKIE, state, OAUTH_STATE_TTL),
      makeCookie(env, NEXT_COOKIE, target, OAUTH_STATE_TTL),
    ],
  );
}

async function exchangeCode(env, code) {
  const body = new URLSearchParams({
    client_id: env.DISCORD_CLIENT_ID,
    client_secret: env.DISCORD_CLIENT_SECRET,
    grant_type: "authorization_code",
    code,
    redirect_uri: env.DISCORD_REDIRECT_URI,
  });
  const response = await fetch(TOKEN_URL, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
    body: body.toString(),
  });
  if (!response.ok) throw new Error("token exchange failed");
  const data = await response.json();
  if (!data.access_token) throw new Error("no access token");
  return data.access_token;
}

async function fetchDiscordUser(accessToken) {
  const response = await fetch(USER_URL, {
    headers: { Authorization: `Bearer ${accessToken}`, Accept: "application/json" },
  });
  if (!response.ok) throw new Error("profile fetch failed");
  const profile = await response.json();
  if (!profile.id) throw new Error("no discord id");
  return {
    id: String(profile.id),
    username: String(profile.username || profile.id),
    display_name: String(profile.global_name || profile.username || profile.id),
  };
}

async function handleCallback(request, env, url) {
  const cookies = readCookies(request);
  const clearOauth = [
    makeCookie(env, STATE_COOKIE, "", 0, true),
    makeCookie(env, NEXT_COOKIE, "", 0, true),
  ];
  const code = url.searchParams.get("code");
  const state = url.searchParams.get("state");
  if (!code || !state || !cookies[STATE_COOKIE] || state !== cookies[STATE_COOKIE]) {
    return jsonResponse(request, env, { error: "Invalid or expired login state." }, 400, {
      "Set-Cookie": clearOauth[0],
    });
  }
  if (!authConfigured(env)) {
    return jsonResponse(
      request,
      env,
      { error: "Discord login is disabled." },
      503,
      { "Set-Cookie": clearOauth[0] },
    );
  }
  let user;
  try {
    const accessToken = await exchangeCode(env, code);
    user = await fetchDiscordUser(accessToken);
  } catch {
    return jsonResponse(request, env, { error: "Discord login failed. Please try again." }, 502, {
      "Set-Cookie": clearOauth[0],
    });
  }
  const now = new Date().toISOString();
  await env.DB.prepare(
    `INSERT INTO users (discord_id, username, display_name, created_at, updated_at)
     VALUES (?, ?, ?, ?, ?)
     ON CONFLICT(discord_id) DO UPDATE SET
       username = excluded.username,
       display_name = excluded.display_name,
       updated_at = excluded.updated_at`
  ).bind(user.id, user.username, user.display_name, now, now).run();
  const sessionToken = crypto.randomUUID() + crypto.randomUUID().replaceAll("-", "");
  const expiresAt = new Date(Date.now() + sessionTtl(env) * 1000).toISOString();
  await env.DB.prepare(
    "INSERT INTO sessions (token, discord_id, created_at, expires_at) VALUES (?, ?, ?, ?)"
  ).bind(sessionToken, user.id, now, expiresAt).run();
  // The fragment is never sent to a server, so the page can pick up the token
  // without exposing it in logs or Referer headers when cookies are blocked.
  const redirectUrl = new URL(validateNext(cookies[NEXT_COOKIE], env), publicOrigin(env));
  redirectUrl.hash = `relic-session=${encodeURIComponent(sessionToken)}`;
  const response = redirectResponse(request, env, redirectUrl.toString());
  for (const cookie of clearOauth) response.headers.append("Set-Cookie", cookie);
  response.headers.append(
    "Set-Cookie",
    makeCookie(env, SESSION_COOKIE, sessionToken, sessionTtl(env)),
  );
  return response;
}

export default {
  // Keeps a free Render web service awake. Set RENDER_HEALTH_URL in
  // wrangler.toml once the Render service URL is known. No-op when unset.
  async scheduled(controller, env) {
    if (!env.RENDER_HEALTH_URL) return;
    try {
      const response = await fetch(env.RENDER_HEALTH_URL, { cache: "no-store" });
      console.log(`render keepalive: ${response.status}`);
    } catch (error) {
      console.error(`render keepalive failed: ${error}`);
    }
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "OPTIONS") {
      const headers = { ...corsHeaders(request, env) };
      if (headers["Access-Control-Allow-Origin"]) {
        headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS";
        headers["Access-Control-Allow-Headers"] =
          "Authorization, Content-Type, X-Requested-With";
        headers["Access-Control-Max-Age"] = "600";
      }
      return new Response(null, { status: 204, headers });
    }

    if (path === "/api/auth/login" && request.method === "GET") {
      return handleLogin(request, env, url);
    }
    if (path === "/api/auth/callback" && request.method === "GET") {
      return handleCallback(request, env, url);
    }
    if (path === "/api/auth/me" && request.method === "GET") {
      try {
        const user = await currentUser(request, env);
        return jsonResponse(request, env, {
          authenticated: Boolean(user),
          auth_enabled: authConfigured(env),
          screenshot_import: false,
          user,
        });
      } catch (error) {
        return jsonResponse(request, env, { error: String(error) }, 500);
      }
    }
    if (path === "/api/auth/logout" && request.method === "POST") {
      const blocked = requirePost(request, env);
      if (blocked) return blocked;
      const token = sessionToken(request);
      if (token) await env.DB.prepare("DELETE FROM sessions WHERE token = ?").bind(token).run();
      const response = jsonResponse(request, env, { ok: true });
      response.headers.append("Set-Cookie", makeCookie(env, SESSION_COOKIE, "", 0, true));
      return response;
    }
    if (path === "/api/collection" && request.method === "GET") {
      try {
        const user = await currentUser(request, env);
        return jsonResponse(request, env, await readCollection(env, user));
      } catch (error) {
        return jsonResponse(request, env, { error: String(error) }, 500);
      }
    }
    if (path === "/api/collection" && request.method === "POST") {
      const blocked = requirePost(request, env);
      if (blocked) return blocked;
      try {
        const length = Number(request.headers.get("Content-Length") || 0);
        if (length > 8 * 1024 * 1024) {
          return jsonResponse(request, env, { error: "Upload is too large" }, 413);
        }
        const payload = await request.json();
        const user = await currentUser(request, env);
        return jsonResponse(request, env, await writeCollection(env, user, payload));
      } catch {
        return jsonResponse(request, env, { error: "Invalid JSON" }, 400);
      }
    }
    if (path === "/api/import-screenshot" && request.method === "POST") {
      return jsonResponse(
        request,
        env,
        { error: "Screenshot recognition requires the local Python server (relic_app_server.py)." },
        501,
      );
    }
    return jsonResponse(request, env, { error: "Unknown API endpoint" }, 404);
  },
};
