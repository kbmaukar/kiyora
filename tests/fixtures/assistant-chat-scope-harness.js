"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const scopeModule = process.argv[2];
require(path.resolve(scopeModule));
const scope = globalThis.KiyoraChatScope;

assert.equal(scope.shouldReset("scope-a", "scope-a"), false);
assert.equal(scope.shouldReset("scope-a", "scope-b"), true);

const active = {
  providerScope: "scope-a",
  requestId: "request-a",
  active: { requestId: "request-a" },
  messages: [
    { role: "user", content: "from endpoint A" },
    { role: "assistant", content: "answer A" },
  ],
};
assert.deepEqual(scope.snapshotHistory(active, "scope-a"), active.messages);
assert.deepEqual(scope.snapshotHistory(active, "scope-b"), []);
assert.equal(scope.ownsTurn(active, "scope-a", "request-a"), true);

active.providerScope = "scope-b";
active.requestId = "request-b";
active.active = { requestId: "request-b" };
assert.equal(scope.ownsTurn(active, "scope-a", "request-a"), false);
assert.deepEqual(scope.snapshotHistory(active, "scope-a"), []);

const legacy = {
  provider: null,
  providerScope: null,
  sessionId: null,
  messages: [
    { role: "user", content: "unscoped legacy prompt" },
  ],
};
const legacyResult = scope.reconcile(legacy, {
  provider: { id: "qwen-local" },
  provider_scope: "scope-qwen",
}, "qwen3");
assert.equal(legacyResult.reset, false);
assert.equal(legacyResult.clearMessages, true);
assert.equal(legacyResult.preserveLegacySession, false);
assert.deepEqual(legacy.messages, []);
assert.equal(legacy.providerScope, "scope-qwen");

const openTab = {
  provider: "openai-compatible",
  providerScope: "scope-a",
  sessionId: "session-a",
  messages: [
    { role: "user", content: "from endpoint A" },
  ],
};
const changed = scope.reconcile(openTab, {
  provider: { id: "openai-compatible" },
  provider_scope: "scope-b",
}, "");
assert.equal(changed.reset, true);
assert.deepEqual(openTab.messages, []);
assert.equal(openTab.sessionId, null);

const opencodeLegacy = {
  provider: null,
  providerScope: null,
  sessionId: "legacy-open-code-session",
  messages: [
    { role: "assistant", content: "must not replay" },
  ],
};
const opencodeResult = scope.reconcile(opencodeLegacy, {
  provider: { id: "opencode" },
  provider_scope: "scope-opencode",
}, "opencode/deepseek-v4.1-flash-free");
assert.equal(opencodeResult.clearMessages, true);
assert.equal(opencodeResult.preserveLegacySession, true);
assert.deepEqual(opencodeLegacy.messages, []);
assert.equal(opencodeLegacy.sessionId, "legacy-open-code-session");
assert.equal(opencodeLegacy.providerScope, "scope-opencode");

const stale = {
  providerScope: "scope-b",
  requestId: "request-a",
  active: { requestId: "request-a" },
};
assert.equal(scope.ownsTurn(stale, "scope-a", "request-a"), false);

process.stdout.write("chat scope harness passed\n");
