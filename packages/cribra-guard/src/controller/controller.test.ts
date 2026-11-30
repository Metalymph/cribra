import assert from "node:assert/strict";
import { test } from "node:test";
import { parseBegin, parseBound } from "./protocol.js";
import type { BeginRequest } from "./protocol.js";
import { authenticateSender, MAX_SESSIONS, SessionRegistry } from "./session.js";
import type { SenderMetadata } from "./session.js";

const EXTENSION = "test-extension";
const ORIGIN = "http://127.0.0.1:43210";
const SENDER: SenderMetadata = {
  id: EXTENSION, url: `${ORIGIN}/fixture?scenario=native-textarea`, origin: ORIGIN,
  tab: { id: 5 }, frameId: 0, documentId: "document-a", documentLifecycle: "active",
};
const REQUEST: BeginRequest = {
  type: "begin", version: 1, requestId: "request-a", snapshotId: "snap_1_a",
  adapter: { id: "cribra.native-form", version: "1.0.0" },
};
function context() {
  const result = authenticateSender(SENDER, EXTENSION);
  assert.ok(result);
  return result;
}

test("sender identity is derived from browser metadata", () => {
  assert.deepEqual(context(), { tabId: 5, frameId: 0, origin: ORIGIN, documentId: "document-a" });
});
for (const [name, changes] of Object.entries({
  "foreign extension": { id: "other" },
  "extension page": { url: "chrome-extension://test-extension/qualification.html", origin: "chrome-extension://test-extension" },
  "missing tab": { tab: undefined },
  "invalid tab": { tab: { id: -1 } },
  "subframe": { frameId: 1 },
  "missing document": { documentId: undefined },
  "inactive document": { documentLifecycle: "cached" },
  "opaque origin": { origin: "null" },
  "origin mismatch": { origin: "http://127.0.0.1:43211" },
  "non-fixture path": { url: `${ORIGIN}/other` },
  "lookalike host": { url: "http://127.0.0.1.example.org:43210/fixture", origin: "http://127.0.0.1.example.org:43210" },
  "non-loopback origin": { url: "https://example.org/fixture", origin: "https://example.org" },
  "credentials": { url: "http://user@127.0.0.1:43210/fixture" },
})) {
  test(`rejects ${name}`, () => assert.equal(authenticateSender({ ...SENDER, ...changes }, EXTENSION), undefined));
}
test("accepts only exact bounded metadata schema", () => {
  assert.deepEqual(parseBegin(REQUEST), REQUEST);
  for (const invalid of [null, [], { ...REQUEST, source: "secret" }, { ...REQUEST, origin: ORIGIN }, { ...REQUEST, tabId: 5 }, { ...REQUEST, approved: true }, { ...REQUEST, version: 2 }, { ...REQUEST, requestId: "" }, { ...REQUEST, snapshotId: "a".repeat(257) }, { ...REQUEST, adapter: { id: "unknown", version: "1.0.0" } }, { ...REQUEST, adapter: { ...REQUEST.adapter, extra: true } }]) {
    assert.equal(parseBegin(invalid), undefined);
  }
});
test("worker creates IDs and correlates a source-free bound response", () => {
  const registry = new SessionRegistry();
  const session = registry.open(context());
  assert.ok(session);
  const bound = session.begin(REQUEST);
  assert.equal(bound.type, "bound");
  if (bound.type !== "bound") return;
  assert.deepEqual(parseBound(bound, REQUEST, ORIGIN), bound);
  assert.equal(bound.identity.tabId, 5);
  assert.equal(bound.identity.origin, ORIGIN);
  assert.equal(bound.identity.frameId, 0);
  assert.equal(bound.documentId, "document-a");
  assert.notEqual(bound.identity.sessionId, bound.identity.submissionId);
  assert.equal(Object.hasOwn(bound.identity, "source"), false);
  assert.equal(registry.size, 1);
});
test("rejects mismatched, malformed or extra response fields", () => {
  const session = new SessionRegistry().open(context());
  assert.ok(session);
  const response = session.begin(REQUEST);
  assert.ok(response.type === "bound");
  for (const invalid of [null, { ...response, source: "secret" }, { ...response, requestId: "old" }, { ...response, identity: { ...response.identity, snapshotId: "old" } }, { ...response, identity: { ...response.identity, origin: "null" } }, { ...response, identity: { ...response.identity, tabId: -1 } }, { ...response, identity: { ...response.identity, frameId: 1 } }, { ...response, identity: { ...response.identity, adapter: { id: "cribra.contenteditable", version: "1.0.0" } } }]) {
    assert.equal(parseBound(invalid, REQUEST, ORIGIN), undefined);
  }
});
test("duplicate begin terminates the session and cannot revive it", () => {
  const registry = new SessionRegistry();
  const session = registry.open(context());
  assert.ok(session);
  assert.equal(session.begin(REQUEST).type, "bound");
  assert.deepEqual(session.begin(REQUEST), { type: "rejected", version: 1, code: "already_bound" });
  assert.equal(registry.size, 0);
  assert.deepEqual(session.begin(REQUEST), { type: "rejected", version: 1, code: "session_closed" });
});
test("malformed first message terminates the session", () => {
  const registry = new SessionRegistry();
  const session = registry.open(context());
  assert.ok(session);
  assert.deepEqual(session.begin({ ...REQUEST, source: "never retained" }), { type: "rejected", version: 1, code: "invalid_message" });
  assert.equal(registry.size, 0);
  assert.equal(session.begin(REQUEST).type, "rejected");
});
test("one active session per document; close allows only a fresh session", () => {
  const registry = new SessionRegistry();
  const first = registry.open(context());
  assert.ok(first);
  assert.equal(registry.open(context()), undefined);
  const a = first.begin(REQUEST);
  first.close();
  const second = registry.open(context());
  assert.ok(second);
  const b = second.begin({ ...REQUEST, snapshotId: "snap_2_b" });
  assert.ok(a.type === "bound" && b.type === "bound");
  assert.notEqual(a.identity.sessionId, b.identity.sessionId);
  assert.notEqual(a.identity.submissionId, b.identity.submissionId);
  first.close();
  assert.equal(registry.size, 1);
});
test("independent tabs and same-origin documents have independent identities", () => {
  const registry = new SessionRegistry();
  const a = registry.open(context());
  const b = registry.open({ ...context(), tabId: 6 });
  const c = registry.open({ ...context(), documentId: "document-b" });
  assert.ok(a && b && c);
  const responses = [a, b, c].map((s) => s.begin(REQUEST));
  assert.equal(new Set(responses.map((r) => r.type === "bound" ? r.identity.sessionId : null)).size, 3);
  a.close();
  assert.equal(registry.size, 2);
});
test("session limit rejects pressure instead of evicting active state", () => {
  const registry = new SessionRegistry();
  for (let n = 0; n < MAX_SESSIONS; n++) assert.ok(registry.open({ ...context(), tabId: n }));
  assert.equal(registry.open({ ...context(), tabId: MAX_SESSIONS }), undefined);
  assert.equal(registry.size, MAX_SESSIONS);
  registry.closeAll();
  assert.equal(registry.size, 0);
});
test("worker restart cannot reuse old sessions", () => {
  const old = new SessionRegistry();
  const first = old.open(context());
  assert.ok(first);
  const a = first.begin(REQUEST);
  old.closeAll();
  assert.equal(first.begin(REQUEST).type, "rejected");
  const second = new SessionRegistry().open(context());
  assert.ok(second);
  const b = second.begin(REQUEST);
  assert.ok(a.type === "bound" && b.type === "bound");
  assert.notEqual(a.identity.sessionId, b.identity.sessionId);
  assert.notEqual(a.identity.submissionId, b.identity.submissionId);
});


// Initial-scan transport and pure orchestration regressions.
import { correlation, parseInitialScan, parseInitialResult, validSource, MAX_CONTROLLER_SOURCE_LENGTH } from "./scan-protocol.js";
import { runInitialScan } from "./initial-scan.js";
import type { BoundResponse } from "./protocol.js";
import type { InitialScanRequest } from "./scan-protocol.js";

function scanFixture(): { bound: BoundResponse; request: InitialScanRequest } {
  const session = new SessionRegistry().open(context());
  assert.ok(session);
  const bound = session.begin(REQUEST);
  assert.ok(bound.type === "bound");
  return { bound, request: { type: "scan_initial", version: 1, ...correlation(bound, "scan-request"), source: "secret fixture" } };
}
function summary(snapshotId: string, findings = 0, candidates = 0, coverage: "complete" | "unsupported" = "complete") {
  return { snapshotId, coverage, findingCount: findings, candidateCount: candidates, findingsBySeverity: { info: 0, low: 0, medium: 0, high: findings, critical: 0 } };
}

test("initial scan accepts well-formed bounded Unicode only", () => {
  for (const source of ["", "A😀日本語", "a".repeat(MAX_CONTROLLER_SOURCE_LENGTH)]) assert.equal(validSource(source), true);
  for (const source of [null, 42, "\ud800", "\udc00", "\ud800x", "x\udfff", "a".repeat(MAX_CONTROLLER_SOURCE_LENGTH + 1)]) assert.equal(validSource(source), false);
});
test("initial scan strictly correlates request to authenticated binding", () => {
  const { bound, request } = scanFixture();
  assert.deepEqual(parseInitialScan(request, bound), request);
  for (const bad of [{ ...request, requestId: bound.requestId }, { ...request, sessionId: "other" }, { ...request, submissionId: "other" }, { ...request, snapshotId: "other" }, { ...request, source: "\ud800" }, { ...request, approved: true }, { ...request, origin: ORIGIN }]) assert.equal(parseInitialScan(bad, bound), undefined);
});
for (const [name, findings, candidates, coverage, phase] of [
  ["clean", 0, 0, "complete", "authorized"],
  ["finding", 1, 0, "complete", "awaiting_review"],
  ["candidate", 0, 1, "complete", "awaiting_review"],
  ["mixed", 1, 1, "complete", "awaiting_review"],
  ["unsupported", 0, 0, "unsupported", "awaiting_review"],
] as const) {
  test(`initial scan policy: ${name}`, async () => {
    const { bound, request } = scanFixture();
    let calls = 0;
    const result = await runInitialScan(bound, request, async (source, snapshot) => {
      calls++;
      assert.equal(source, request.source);
      return summary(snapshot, findings, candidates, coverage);
    }, () => true);
    assert.equal(calls, 1);
    assert.equal(result?.phase, phase);
    assert.deepEqual(parseInitialResult(result, correlation(bound, request.requestId)), result);
    assert.equal(JSON.stringify(result).includes(request.source), false);
  });
}
test("initial scan error is fixed and source-free", async () => {
  const { bound, request } = scanFixture();
  const result = await runInitialScan(bound, request, async () => { throw new Error(request.source); }, () => true);
  assert.ok(result?.phase === "blocked");
  assert.equal(result.reason, "scan_failed");
  assert.equal(JSON.stringify(result).includes(request.source), false);
});
test("malformed or unrelated scanner summary blocks", async () => {
  const { bound, request } = scanFixture();
  for (const value of [null, summary("other"), { ...summary(request.snapshotId), findingCount: 1 }]) {
    const result = await runInitialScan(bound, request, async () => value, () => true);
    assert.ok(result?.phase === "blocked");
    assert.equal(result.reason, "malformed_scan_response");
  }
});
test("disconnect during in-flight scan suppresses the late result", async () => {
  const { bound, request } = scanFixture();
  let live = true;
  let complete!: (value: unknown) => void;
  const pending = runInitialScan(bound, request, () => new Promise((resolve) => { complete = resolve; }), () => live);
  live = false;
  complete(summary(request.snapshotId));
  assert.equal(await pending, undefined);
});
test("closed session never starts a scanner operation", async () => {
  const { bound, request } = scanFixture();
  let calls = 0;
  assert.equal(await runInitialScan(bound, request, async () => { calls++; return null; }, () => false), undefined);
  assert.equal(calls, 0);
});
test("client rejects stale, inconsistent or extra result fields", async () => {
  const { bound, request } = scanFixture();
  const ids = correlation(bound, request.requestId);
  const result = await runInitialScan(bound, request, async () => summary(request.snapshotId), () => true);
  assert.ok(result !== undefined);
  for (const bad of [{ ...result, snapshotId: "old" }, { ...result, requestId: "old" }, { ...result, sessionId: "old" }, { ...result, source: request.source }, { ...result, phase: "awaiting_review" }, { ...result, summary: summary(request.snapshotId, 1) }]) assert.equal(parseInitialResult(bad, ids), undefined);
});
