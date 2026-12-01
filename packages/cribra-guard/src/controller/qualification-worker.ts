/** Content-qualification entry only. Production keeps its existing worker. */
import { scanControllerSource } from "../service-worker.js";
import { CONTROLLER_PORT } from "./protocol.js";
import type { BoundResponse } from "./protocol.js";
import { authenticateSender, SessionRegistry } from "./session.js";
import { correlation, parseInitialScan } from "./scan-protocol.js";
import { runInitialScan } from "./initial-scan.js";
import type { GuardState } from "../guard/machine.js";
import { parseReviewRequest } from "./review-protocol.js";
import { applyReview } from "./review.js";

const registry = new SessionRegistry();
const activeClosers = new Set<() => void>();
const MAX_IN_FLIGHT = 4;
const SCAN_TIMEOUT_MS = 10_000;
let inFlight = 0;
chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== CONTROLLER_PORT) { port.disconnect(); return; }
  const context = authenticateSender(port.sender, chrome.runtime.id);
  const session = context === undefined ? undefined : registry.open(context);
  if (session === undefined) { port.disconnect(); return; }
  let bound: BoundResponse | undefined;
  let scanned = false;
  let scanRequestId: string | undefined;
  let guardState: GuardState | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const current = () => session.isActive();
  const close = () => {
    if (timer !== undefined) clearTimeout(timer);
    session.close();
    bound = undefined;
    guardState = undefined;
    scanRequestId = undefined;
    activeClosers.delete(close);
    try { port.disconnect(); } catch { /* Already disconnected. */ }
  };
  activeClosers.add(close);
  port.onDisconnect.addListener(() => { void chrome.runtime.lastError; close(); });
  port.onMessage.addListener((message: unknown) => {
    try {
      if (!current()) { close(); return; }
      if (bound === undefined) {
        const result = session.begin(message);
        port.postMessage(result);
        if (result.type === "rejected") close();
        else bound = result;
        return;
      }
      if (scanned) {
        if (guardState === undefined || scanRequestId === undefined) { close(); return; }
        const decision = parseReviewRequest(message, bound, scanRequestId);
        if (decision === undefined) { close(); return; }
        const outcome = applyReview(guardState, decision);
        if (outcome === undefined) { close(); return; }
        // Commit the state before emitting the reply; repeated decisions cannot revive it.
        guardState = outcome.state;
        port.postMessage(outcome.response);
        return;
      }
      // A port accepts one initial scan and at most one valid review decision.
      const request = parseInitialScan(message, bound);
      if (request === undefined) { close(); return; }
      scanned = true;
      scanRequestId = request.requestId;
      const identity = correlation(bound, request.requestId);
      if (inFlight >= MAX_IN_FLIGHT) {
        port.postMessage({ type: "scan_result", version: 1, ...identity, phase: "blocked", reason: "busy" });
        return;
      }
      inFlight++;
      timer = setTimeout(() => {
        try { if (current()) port.postMessage({ type: "scan_result", version: 1, ...identity, phase: "blocked", reason: "timeout" }); }
        catch { /* Disconnected before the timeout reply. */ }
        finally { close(); }
      }, SCAN_TIMEOUT_MS);
      void runInitialScan(bound, request, scanControllerSource, current, (next) => {
        if (current()) guardState = next;
      }).then((result) => {
        if (!current()) return;
        if (result === undefined) { close(); return; }
        port.postMessage(result);
      }).catch(() => close()).finally(() => {
        if (timer !== undefined) clearTimeout(timer);
        inFlight--;
      });
    } catch { close(); }
  });
});
chrome.runtime.onSuspend.addListener(() => {
  for (const close of activeClosers) close();
  registry.closeAll();
});
