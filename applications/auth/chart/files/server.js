const http = require('http');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const SSO_COOKIE = '__Host-fraguinha_sso';
const APP_COOKIE = '__Host-fraguinha_app';
const COOKIE_MAX_AGE = 86400 * 7;
const CODE_TTL_MS = 30 * 1000;
const RATE_WINDOW_MS = 15 * 60 * 1000;
const RATE_MAX_FAILURES = 5;
const MAX_BODY = 65536;

function hasOwn(obj, key) {
  return Object.prototype.hasOwnProperty.call(obj, key);
}

function sha256(value) {
  return crypto.createHash('sha256').update(value).digest();
}

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > MAX_BODY) {
        req.destroy();
        reject(new Error('too large'));
      } else {
        chunks.push(chunk);
      }
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString()));
    req.on('error', reject);
  });
}

function parseCookie(header, name) {
  if (!header) return '';
  for (const part of header.split(';')) {
    const idx = part.indexOf('=');
    if (idx === -1) continue;
    if (part.slice(0, idx).trim() === name) {
      return part.slice(idx + 1).trim();
    }
  }
  return '';
}

function normalizeHost(raw) {
  if (!raw || typeof raw !== 'string') return '';
  return raw.split(',')[0].trim().split(':')[0].toLowerCase();
}

function isAllowedHost(hostname, allowedDomain) {
  if (!hostname || !allowedDomain) return false;
  const cleanHost = normalizeHost(hostname);
  const cleanDomain = allowedDomain.toLowerCase();
  return cleanHost === cleanDomain || cleanHost.endsWith('.' + cleanDomain);
}

function renderPortalHtml(displayName, user, apps) {
  const links = (apps || []).map((app) => (
    `<a class="btn" href="${escapeHtml(app.url)}">${escapeHtml(app.name)}</a>`
  )).join('');
  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <title>Signed In</title>
  <link rel="stylesheet" href="https://fonts.googleapis.com/css?family=Jura:400,700">
  <style>
    * { margin: 0; padding: 0; box-sizing: border-box; font-family: Jura, sans-serif; }
    html { color-scheme: light dark; }
    body { min-height: 100dvh; display: flex; align-items: center; justify-content: center; padding: 24px; background: #222; color: #fff; }
    .card { width: 100%; max-width: 19rem; text-align: center; }
    .title { margin-bottom: 0.5rem; font-size: 1.8rem; font-weight: 700; text-transform: uppercase; color: #b6262c; }
    .subtitle { margin-bottom: 1.5rem; font-size: 0.95rem; opacity: 0.85; }
    .btn { display: flex; align-items: center; justify-content: center; width: 100%; min-height: 48px; margin-bottom: 0.75rem; border: 1px solid #666; border-radius: 0.2em; font-size: 1rem; font-weight: 700; text-transform: uppercase; text-decoration: none; color: #fff; background: rgb(82, 82, 82); transition: background 0.35s, border-color 0.35s; }
    .btn:hover, .btn:focus-visible { background: #b6262c; border-color: #b6262c; outline: none; }
    .logout { margin-top: 0.75rem; background: transparent; font-size: 0.85rem; opacity: 0.8; }
    @media (prefers-color-scheme: light) {
      body { background: #fff; color: #000; }
      .btn { border-color: #ccc; color: #000; background: rgb(229, 229, 229); }
      .btn:hover, .btn:focus-visible { color: #fff; background: #b6262c; border-color: #b6262c; }
      .logout { background: transparent; }
    }
  </style>
</head>
<body>
  <main class="card">
    <h1 class="title">${escapeHtml(displayName || user)}</h1>
    <p class="subtitle">Signed in as ${escapeHtml(user)}</p>
    ${links}
    <a class="btn logout" href="/logout">Sign out everywhere</a>
  </main>
</body>
</html>`;
}

function createAuthServer(options = {}) {
  const authUsers = options.authUsers || JSON.parse(process.env.AUTH_USERS || '{}');
  const configuredUsers = options.users || JSON.parse(process.env.USERS_CONFIG || '{}');
  const apps = options.apps || JSON.parse(process.env.APPS_CONFIG || '[]');
  const allowedDomain = options.allowedDomain ?? process.env.ALLOWED_DOMAIN ?? 'fraguinha.com';
  const authHost = normalizeHost(options.authHost ?? process.env.AUTH_HOST ?? 'auth.fraguinha.com');
  const cookieSecure = options.cookieSecure ?? (process.env.COOKIE_SECURE !== 'false');
  const rateMaxFailures = options.rateMaxFailures ?? RATE_MAX_FAILURES;
  const rateWindowMs = options.rateWindowMs ?? RATE_WINDOW_MS;
  const loginHtml = options.loginHtml ?? fs.readFileSync(path.join(__dirname, 'login.html'));

  const secret = sha256(JSON.stringify(authUsers) + '|fraguinha-host-sso-v2');
  const dummyHash = sha256('fraguinha-sso-dummy-password');

  const aliasMap = new Map();
  const profileMap = new Map();
  const consumedCodes = new Map();
  const revokedBefore = new Map();
  const failedAttempts = new Map();

  for (const [canonical, rawCfg] of Object.entries(configuredUsers)) {
    const key = canonical.trim().toLowerCase();
    const cfg = rawCfg || {};
    const authKey = String(cfg.authKey || key).trim().toLowerCase();
    const displayName = String(cfg.displayName || key);
    profileMap.set(key, { user: key, authKey, displayName });
    aliasMap.set(key, key);
    aliasMap.set(authKey, key);
    if (Array.isArray(cfg.aliases)) {
      for (const alias of cfg.aliases) {
        const cleanAlias = String(alias || '').trim().toLowerCase();
        if (cleanAlias) aliasMap.set(cleanAlias, key);
      }
    }
  }

  for (const rawKey of Object.keys(authUsers)) {
    const clean = rawKey.trim().toLowerCase();
    if (!aliasMap.has(clean)) {
      aliasMap.set(clean, clean);
      profileMap.set(clean, { user: clean, authKey: rawKey, displayName: clean });
    }
  }

  function pruneMaps(now) {
    for (const [jti, exp] of consumedCodes.entries()) {
      if (exp <= now) consumedCodes.delete(jti);
    }
    for (const [bucket, timestamps] of failedAttempts.entries()) {
      const fresh = timestamps.filter((t) => now - t < rateWindowMs);
      if (fresh.length === 0) failedAttempts.delete(bucket);
      else failedAttempts.set(bucket, fresh);
    }
  }

  function clientIp(req) {
    const xff = String(req.headers['x-forwarded-for'] || '').split(',')[0].trim();
    return xff || req.socket?.remoteAddress || 'unknown';
  }

  function isRateLimited(ip, username) {
    const now = Date.now();
    pruneMaps(now);
    const ipList = failedAttempts.get('ip:' + ip) || [];
    if (ipList.length >= rateMaxFailures * 2) return true;
    if (username) {
      const userList = failedAttempts.get('u:' + ip + ':' + username) || [];
      if (userList.length >= rateMaxFailures) return true;
    }
    return false;
  }

  function recordFailure(ip, username) {
    const now = Date.now();
    const ipKey = 'ip:' + ip;
    failedAttempts.set(ipKey, [...(failedAttempts.get(ipKey) || []), now]);
    if (username) {
      const uKey = 'u:' + ip + ':' + username;
      failedAttempts.set(uKey, [...(failedAttempts.get(uKey) || []), now]);
    }
  }

  function clearFailures(ip, username) {
    if (username) failedAttempts.delete('u:' + ip + ':' + username);
  }

  function resolveProfile(input) {
    if (!input || typeof input !== 'string') return null;
    const clean = input.trim().toLowerCase();
    const canonical = aliasMap.get(clean);
    if (!canonical) return null;
    return profileMap.get(canonical) || null;
  }

  function expectedPasswordFor(profile) {
    if (!profile) return '';
    for (const candidate of [profile.user, profile.authKey]) {
      if (hasOwn(authUsers, candidate) && typeof authUsers[candidate] === 'string' && authUsers[candidate]) {
        return authUsers[candidate];
      }
      for (const [k, v] of Object.entries(authUsers)) {
        if (k.trim().toLowerCase() === candidate && typeof v === 'string' && v) {
          return v;
        }
      }
    }
    return '';
  }

  function verifyCredentials(username, password) {
    const profile = resolveProfile(username);
    const expected = expectedPasswordFor(profile);
    const givenHash = sha256(String(password || ''));
    const expectedHash = expected ? sha256(expected) : dummyHash;
    const match = crypto.timingSafeEqual(givenHash, expectedHash);
    return expected && match ? profile : null;
  }

  function sign(payload) {
    return crypto.createHmac('sha256', secret).update(payload).digest('base64url');
  }

  function signObject(obj) {
    const payload = Buffer.from(JSON.stringify(obj)).toString('base64url');
    return payload + '.' + sign(payload);
  }

  function verifySignedObject(token) {
    if (!token || typeof token !== 'string') return null;
    try {
      const [payload, sig] = token.split('.');
      if (!payload || !sig) return null;
      const expected = sign(payload);
      if (sig.length !== expected.length || !crypto.timingSafeEqual(Buffer.from(sig), Buffer.from(expected))) {
        return null;
      }
      return JSON.parse(Buffer.from(payload, 'base64url').toString());
    } catch {
      return null;
    }
  }

  function issueSessionToken(user, aud) {
    const now = Date.now();
    return signObject({
      typ: 'session',
      user,
      aud: normalizeHost(aud),
      iat: now,
      exp: now + COOKIE_MAX_AGE * 1000
    });
  }

  function issueExchangeCode(user, targetUrl) {
    const parsed = new URL(targetUrl);
    const now = Date.now();
    return signObject({
      typ: 'code',
      user,
      aud: normalizeHost(parsed.hostname),
      next: parsed.pathname + parsed.search,
      jti: crypto.randomBytes(16).toString('base64url'),
      iat: now,
      exp: now + CODE_TTL_MS
    });
  }

  function validateSessionCookie(req, cookieName, expectedAud) {
    const token = parseCookie(req.headers.cookie, cookieName);
    const data = verifySignedObject(token);
    if (!data || data.typ !== 'session' || typeof data.user !== 'string') return null;
    if (data.exp <= Date.now()) return null;
    if (normalizeHost(data.aud) !== normalizeHost(expectedAud)) return null;
    const cutoff = revokedBefore.get(data.user) || 0;
    if ((data.iat || 0) < cutoff) return null;
    const profile = resolveProfile(data.user);
    if (!profile || !expectedPasswordFor(profile)) return null;
    return profile;
  }

  function consumeExchangeCode(code, expectedHost) {
    const now = Date.now();
    pruneMaps(now);
    const data = verifySignedObject(code);
    if (!data || data.typ !== 'code' || typeof data.user !== 'string' || typeof data.jti !== 'string') {
      return null;
    }
    if (data.exp <= now) return null;
    if (normalizeHost(data.aud) !== normalizeHost(expectedHost)) return null;
    if (consumedCodes.has(data.jti)) return null;
    const cutoff = revokedBefore.get(data.user) || 0;
    if ((data.iat || 0) < cutoff) return null;
    const profile = resolveProfile(data.user);
    if (!profile || !expectedPasswordFor(profile)) return null;
    consumedCodes.set(data.jti, data.exp);
    const nextPath = typeof data.next === 'string' && /^\/(?![/\\])/.test(data.next) && !data.next.startsWith('/_auth/callback')
      ? data.next
      : '/';
    return { profile, nextPath };
  }

  function hostCookieHeader(name, value, maxAge) {
    const parts = [
      `${name}=${value}`,
      'Path=/',
      'HttpOnly',
      'SameSite=Lax',
      'Max-Age=' + maxAge
    ];
    if (cookieSecure) parts.push('Secure');
    return parts.join('; ');
  }

  function safeRedirect(raw) {
    if (!raw || typeof raw !== 'string') return '';
    if (/^\/(?![/\\])/.test(raw)) {
      if (raw.startsWith('/login') || raw.startsWith('/logout') || raw.startsWith('/authorize')) return '';
      return raw;
    }
    try {
      const parsed = new URL(raw);
      if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return '';
      if (cookieSecure && parsed.protocol !== 'https:') return '';
      if (!isAllowedHost(parsed.hostname, allowedDomain)) return '';
      if (normalizeHost(parsed.hostname) === authHost && (parsed.pathname.startsWith('/login') || parsed.pathname.startsWith('/logout') || parsed.pathname.startsWith('/authorize'))) {
        return '';
      }
      return parsed.toString();
    } catch {
      return '';
    }
  }

  function loginQuery(rd, flag) {
    const parts = [];
    if (flag) parts.push(flag);
    if (rd) parts.push('rd=' + encodeURIComponent(rd));
    return parts.length ? '?' + parts.join('&') : '';
  }

  function buildCallbackRedirect(profile, rd) {
    if (!rd || rd.startsWith('/')) {
      return rd || '/';
    }
    const parsed = new URL(rd);
    if (normalizeHost(parsed.hostname) === authHost) {
      return parsed.toString();
    }
    const code = issueExchangeCode(profile.user, parsed.toString());
    return `${parsed.origin}/_auth/callback?code=${encodeURIComponent(code)}`;
  }

  function buildForwardedUrl(req) {
    const proto = String(req.headers['x-forwarded-proto'] || (cookieSecure ? 'https' : 'http')).split(',')[0].trim();
    const host = normalizeHost(req.headers['x-forwarded-host'] || req.headers.host || '');
    const uri = String(req.headers['x-forwarded-uri'] || '/');
    const safePath = /^\/(?![/\\])/.test(uri) ? uri : '/';
    if (!host || !isAllowedHost(host, allowedDomain)) return '';
    return `${proto}://${host}${safePath}`;
  }

  function isApiOrUpgrade(req) {
    const method = String(req.headers['x-forwarded-method'] || req.method || 'GET').toUpperCase();
    if (method !== 'GET' && method !== 'HEAD') return true;
    if (req.headers.upgrade) return true;
    const uri = String(req.headers['x-forwarded-uri'] || '/').split('?')[0];
    if (uri === '/api' || uri.startsWith('/api/') || uri === '/_auth/whoami' || uri === '/manifest.webmanifest') {
      return true;
    }
    const accept = String(req.headers.accept || '').toLowerCase();
    if (accept.includes('application/json') && !accept.includes('text/html')) return true;
    return false;
  }

  const server = http.createServer(async (req, res) => {
    const [pathname, rawSearch = ''] = (req.url || '/').split('?');
    const searchParams = new URLSearchParams(rawSearch);
    const proto = cookieSecure ? 'https' : 'http';

    if (pathname === '/healthz') {
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
      return res.end('ok');
    }

    if (pathname === '/verify') {
      const forwardedHost = normalizeHost(req.headers['x-forwarded-host'] || req.headers.host || '');
      const forwardedUri = String(req.headers['x-forwarded-uri'] || '/');
      const [fwdPath, fwdSearch = ''] = forwardedUri.split('?');

      if (fwdPath === '/_auth/callback' && forwardedHost && isAllowedHost(forwardedHost, allowedDomain)) {
        const code = new URLSearchParams(fwdSearch).get('code') || '';
        const exchanged = consumeExchangeCode(code, forwardedHost);
        if (exchanged) {
          const appToken = issueSessionToken(exchanged.profile.user, forwardedHost);
          res.writeHead(302, {
            Location: `${proto}://${forwardedHost}${exchanged.nextPath}`,
            'Cache-Control': 'no-store',
            'Set-Cookie': hostCookieHeader(APP_COOKIE, appToken, COOKIE_MAX_AGE)
          });
          return res.end();
        }
        res.writeHead(302, {
          Location: `${proto}://${authHost}/login` + loginQuery(`${proto}://${forwardedHost}/`, false),
          'Cache-Control': 'no-store'
        });
        return res.end();
      }

      if (fwdPath === '/_auth/logout' && forwardedHost && isAllowedHost(forwardedHost, allowedDomain)) {
        const current = validateSessionCookie(req, APP_COOKIE, forwardedHost);
        if (current) {
          revokedBefore.set(current.user, Date.now());
        }
        res.writeHead(302, {
          Location: `${proto}://${authHost}/logout` + loginQuery(`${proto}://${forwardedHost}/`, false),
          'Cache-Control': 'no-store',
          'Set-Cookie': hostCookieHeader(APP_COOKIE, '', 0)
        });
        return res.end();
      }

      const profile = forwardedHost ? validateSessionCookie(req, APP_COOKIE, forwardedHost) : null;
      if (profile) {
        res.writeHead(200, {
          'Cache-Control': 'no-store',
          'X-Auth-User': profile.user
        });
        return res.end();
      }

      const authBase = `${proto}://${authHost}`;
      if (isApiOrUpgrade(req)) {
        res.writeHead(401, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
        return res.end(JSON.stringify({ error: 'unauthorized', loginUrl: `${authBase}/login` }));
      }
      const rd = safeRedirect(buildForwardedUrl(req));
      res.writeHead(302, {
        Location: `${authBase}/authorize` + loginQuery(rd, false),
        'Cache-Control': 'no-store'
      });
      return res.end();
    }

    if (pathname === '/authorize' && (req.method === 'GET' || req.method === 'HEAD')) {
      const rd = safeRedirect(searchParams.get('rd') || '');
      const profile = validateSessionCookie(req, SSO_COOKIE, authHost);
      if (profile) {
        const target = buildCallbackRedirect(profile, rd);
        res.writeHead(302, { Location: target, 'Cache-Control': 'no-store' });
        return res.end();
      }
      res.writeHead(302, {
        Location: '/login' + loginQuery(rd, false),
        'Cache-Control': 'no-store'
      });
      return res.end();
    }

    if (pathname === '/whoami') {
      const profile = validateSessionCookie(req, SSO_COOKIE, authHost);
      if (!profile) {
        res.writeHead(401, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
        return res.end(JSON.stringify({ error: 'unauthorized' }));
      }
      res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
      return res.end(JSON.stringify({ user: profile.user, displayName: profile.displayName }));
    }

    if (pathname === '/login' && req.method === 'POST') {
      const rdFromQuery = safeRedirect(searchParams.get('rd') || '');
      let body;
      try {
        body = await readBody(req);
      } catch {
        res.writeHead(413);
        return res.end();
      }
      let username = '';
      let password = '';
      let rdFromBody = '';
      const contentType = String(req.headers['content-type'] || '').toLowerCase();
      if (contentType.includes('application/json')) {
        try {
          const parsed = JSON.parse(body);
          username = String(parsed.username || '');
          password = String(parsed.password || '');
          rdFromBody = safeRedirect(String(parsed.rd || ''));
        } catch {}
      } else {
        const params = new URLSearchParams(body);
        username = params.get('username') || '';
        password = params.get('password') || '';
        rdFromBody = safeRedirect(params.get('rd') || '');
      }

      const rd = rdFromQuery || rdFromBody;
      const cleanUser = username.trim().toLowerCase();
      const ip = clientIp(req);

      if (isRateLimited(ip, cleanUser)) {
        res.writeHead(302, {
          Location: '/login' + loginQuery(rd, 'locked'),
          'Cache-Control': 'no-store'
        });
        return res.end();
      }

      const profile = verifyCredentials(username, password);
      if (profile) {
        clearFailures(ip, cleanUser);
        const ssoToken = issueSessionToken(profile.user, authHost);
        const location = buildCallbackRedirect(profile, rd);
        res.writeHead(302, {
          Location: location,
          'Cache-Control': 'no-store',
          'Set-Cookie': hostCookieHeader(SSO_COOKIE, ssoToken, COOKIE_MAX_AGE)
        });
        return res.end();
      }

      recordFailure(ip, cleanUser);
      res.writeHead(302, {
        Location: '/login' + loginQuery(rd, 'error'),
        'Cache-Control': 'no-store'
      });
      return res.end();
    }

    if (pathname === '/login' && (req.method === 'GET' || req.method === 'HEAD')) {
      const rd = safeRedirect(searchParams.get('rd') || '');
      const profile = validateSessionCookie(req, SSO_COOKIE, authHost);
      if (profile && rd) {
        res.writeHead(302, { Location: buildCallbackRedirect(profile, rd), 'Cache-Control': 'no-store' });
        return res.end();
      }
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
      return res.end(req.method === 'HEAD' ? undefined : loginHtml);
    }

    if (pathname === '/logout') {
      const rd = safeRedirect(searchParams.get('rd') || '');
      const profile = validateSessionCookie(req, SSO_COOKIE, authHost);
      if (profile) {
        revokedBefore.set(profile.user, Date.now());
      }
      res.writeHead(302, {
        Location: '/login' + loginQuery(rd, false),
        'Cache-Control': 'no-store',
        'Set-Cookie': hostCookieHeader(SSO_COOKIE, '', 0)
      });
      return res.end();
    }

    if (pathname === '/' && (req.method === 'GET' || req.method === 'HEAD')) {
      const profile = validateSessionCookie(req, SSO_COOKIE, authHost);
      if (!profile) {
        res.writeHead(302, { Location: '/login', 'Cache-Control': 'no-store' });
        return res.end();
      }
      const html = renderPortalHtml(profile.displayName, profile.user, apps);
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
      return res.end(req.method === 'HEAD' ? undefined : html);
    }

    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('Not Found');
  });

  return server;
}

if (require.main === module) {
  const PORT = Number(process.env.PORT) || 3000;
  const server = createAuthServer();
  process.on('SIGTERM', () => {
    server.close(() => process.exit(0));
    server.closeAllConnections?.();
  });
  server.listen(PORT);
}

module.exports = { createAuthServer, SSO_COOKIE, APP_COOKIE };
