"use strict";

// Narrow the side effects of a single *upstream* refusal on a direct route.
// No credentials, payloads, or error strings are carried between requests.
const recent = new Map();
const windowMs = 30_000;
const maxConnections = 512;

function directKey(auth) {
  return Boolean(auth?.apiKey && !auth.accessToken && !auth.refreshToken &&
    !auth.providerSpecificData?.extraApiKeys?.length);
}

function requestScoped(id, auth, result, headers) {
  const status = result.status;
  if (!id || !directKey(auth) || (status !== 401 && status !== 503)) return false;
  if (!headers || typeof headers.has !== "function") return false;
  for (const name of ["retry-after", "retry-after-ms", "x-ratelimit-reset",
      "www-authenticate", "proxy-authenticate"]) {
    if (headers.has(name) || result.response?.headers?.has(name)) return false;
  }
  if (status === 401) {
    // An ambiguous 401, a credential error and a challenge retain native handling.
    const info = [result.errorCode, result.errorType, result.rawMessage ?? result.error,
      result.upstreamErrorBody?.error?.code, result.upstreamErrorBody?.error?.message].join(" ");
    if (/auth|invalid|expired|revok|disabled|suspend|token|credential|api[-_ ]?key|signature|account|quota/i.test(info) ||
        !/(?:^|[^a-z])(?:deny|denied|refusal|refused|forbidden|policy)(?:[^a-z]|$)/i.test(info)) return false;
  }
  // Allow one new independent request. Repetition goes through the usual
  // circuit breaker, even if the peer alternates between these two statuses.
  const now = performance.now();
  for (const [key, at] of recent) if (now - at >= windowMs) recent.delete(key);
  if (recent.has(id) || recent.size >= maxConnections) return false;
  recent.set(id, now);
  return true;
}

function recovered(id) {
  recent.delete(id);
}

function hint(headers, profile) {
  if (!profile?.useUpstreamRetryHints) return 0;
  const value = headers?.get?.("retry-after")?.trim();
  if (!value) return 0;
  const ms = /^\d+$/.test(value) ? Number(value) * 1000 :
    (/^[a-z]{3}, .* GMT$/i.test(value) ? Date.parse(value) - Date.now() : NaN);
  const cap = profile.maxCooldownMs ?? 1800000;
  return Number.isFinite(ms) && ms > 0 && cap > 0 ? Math.min(cap, ms) : 0;
}

function backoff(base, headers, profile) {
  const wait = hint(headers, profile);
  if (!wait) return base;
  const delay = Math.max(base.cooldownMs || 0, wait);
  return {...base, cooldownMs: delay, baseCooldownMs: delay, usedUpstreamRetryHint: true};
}

module.exports = {directKey, requestScoped, recovered, hint, backoff};
