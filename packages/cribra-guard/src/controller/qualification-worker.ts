/** Content-qualification entry only. Production keeps its existing worker. */
import { scanControllerSource } from "../service-worker.js";
import { CONTROLLER_PORT } from "./protocol.js";
import type { BoundResponse } from "./protocol.js";
import { authenticateSender, SessionRegistry } from "./session.js";
import { correlation, parseInitialScan } from "./scan-protocol.js";
import { runInitialScan } from "./initial-scan.js";

const registry = new SessionRegistry();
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
  let timer: ReturnType<typeof setTimeout> | undefined;
  const current = () => session.isActive();
  const close = () => {
    if (timer !== undefined) clearTimeout(timer);
    session.close();
    bound = undefined;
    try { port.disconnect(); } catch { /* Already disconnected. */ }
  };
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
      // A port can carry one initial scan only. No consent, transform or dispatch.
      const request = parseInitialScan(message, bound);
      if (scanned || request === undefined) { close(); return; }
      scanned = true;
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
      void runInitialScan(bound, request, scanControllerSource, current).then((result) => {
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
chrome.runtime.onSuspend.addListener(() => registry.closeAll());
