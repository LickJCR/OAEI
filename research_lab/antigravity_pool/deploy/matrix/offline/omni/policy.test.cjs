"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {requestScoped, recovered, hint, backoff} = require("./policy.cjs");

const key = {apiKey: "fixture"};
const refusal = {status: 401, rawMessage: "Request denied by policy"};
const down = {status: 503};
const headers = () => new Headers();

test("upstream refusal affects only this request until repeated", () => {
  assert.equal(requestScoped("a", key, refusal, headers()), true);
  assert.equal(requestScoped("a", key, refusal, headers()), false);
  assert.equal(requestScoped("b", key, down, headers()), true);
  assert.equal(requestScoped("b", key, refusal, headers()), false);
  recovered("a");
  assert.equal(requestScoped("a", key, down, headers()), true);
  assert.equal(requestScoped("a", key, down, headers()), false);
});

test("no exception for missing information, credential signals, challenges or rate limits", () => {
  for (const text of ["", "Unauthorized", "Invalid key", "API key denied",
      "Denied: token expired", "Account disabled", "Credential revoked", "denied due to quota"]) {
    assert.equal(requestScoped("c", key, {status:401, rawMessage:text}, headers()), false);
  }
  assert.equal(requestScoped("c", key, {...refusal, errorCode:"invalid_api_key"}, headers()), false);
  assert.equal(requestScoped("c", key, refusal, null), false);
  for (const status of [400, 403, 429, 500, 502]) {
    assert.equal(requestScoped("c", key, {status}, headers()), false);
  }
  for (const name of ["www-authenticate", "retry-after", "retry-after-ms", "x-ratelimit-reset"]) {
    const h = new Headers({[name]:"5"});
    assert.equal(requestScoped("c", key, refusal, h), false);
    assert.equal(requestScoped("c", key, {...down, response:{headers:h}}, headers()), false);
  }
});

test("native behavior remains for OAuth, empty auth and secondary keys", () => {
  for (const auth of [{}, {...key,accessToken:"test"}, {...key,refreshToken:"test"},
      {...key,providerSpecificData:{extraApiKeys:["test"]}}]) {
    assert.equal(requestScoped("d", auth, refusal, headers()), false);
    assert.equal(requestScoped("d", auth, down, headers()), false);
  }
});

test("a valid explicit hint respects opt-out, a configured cap and longer backoff", () => {
  const base={cooldownMs:2000}, profile={useUpstreamRetryHints:true,maxCooldownMs:10000};
  const hdr=value=>new Headers({"Retry-After":value});
  for (const v of ["0", "-3", "3.5", "not a time", "Wed, 21 Oct 2015 07:28:00 GMT"]) {
    assert.equal(backoff(base,hdr(v),profile),base);
  }
  assert.equal(backoff(base,hdr("5"),{}),base);
  assert.equal(backoff(base,hdr("5"),profile).cooldownMs,5000);
  assert.equal(backoff(base,hdr("1"),profile).cooldownMs,2000);
  assert.equal(backoff(base,hdr("120"),profile).cooldownMs,10000);
  const ms=hint(hdr(new Date(Date.now()+7000).toUTCString()),profile);
  assert.ok(ms<=7000 && ms>5000);
});
