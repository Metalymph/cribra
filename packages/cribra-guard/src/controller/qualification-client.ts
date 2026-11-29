/** Metadata-only client for the isolated-world qualification hook. */
import type { SubmissionInterceptor } from "../content/interceptor.js";
import { CONTROLLER_PORT, parseBound } from "./protocol.js";
import type { BeginRequest, BoundResponse } from "./protocol.js";

export type BindingResult =
  | { readonly status: "bound"; readonly binding: BoundResponse }
  | { readonly status: "blocked"; readonly reason: "busy" | "snapshot_unavailable" | "transport_failure" | "timeout" | "invalid_response" };

export class QualificationControllerClient {
  private port: chrome.runtime.Port | undefined;
  private snapshotId: string | undefined;
  private binding: BoundResponse | undefined;
  private cancelPending: (() => void) | undefined;

  constructor(private readonly interceptor: SubmissionInterceptor) {}

  /** Does not scan, authorize, write or submit. A closed binding cannot resume. */
  begin(snapshotId: string): Promise<BindingResult> {
    if (this.port !== undefined) return Promise.resolve({ status: "blocked", reason: "busy" });
    if (!this.interceptor.verifySnapshot(snapshotId)) return Promise.resolve({ status: "blocked", reason: "snapshot_unavailable" });
    const capture = this.interceptor.history().find((entry) => entry.kind === "captured" && entry.snapshotId === snapshotId);
    if (capture?.kind !== "captured") return Promise.resolve({ status: "blocked", reason: "snapshot_unavailable" });
    const request: BeginRequest = {
      type: "begin", version: 1, requestId: crypto.randomUUID(), snapshotId,
      adapter: { ...capture.identity },
    };
    let port: chrome.runtime.Port;
    try { port = chrome.runtime.connect({ name: CONTROLLER_PORT }); }
    catch { this.interceptor.releaseSnapshot(snapshotId); return Promise.resolve({ status: "blocked", reason: "transport_failure" }); }
    this.port = port;
    this.snapshotId = snapshotId;
    return new Promise((resolve) => {
      let pending = true;
      const settle = (result: BindingResult): void => {
        if (!pending) return;
        pending = false;
        clearTimeout(timer);
        this.cancelPending = undefined;
        resolve(result);
      };
      const fail = (reason: Extract<BindingResult, { status: "blocked" }>["reason"]): void => {
        settle({ status: "blocked", reason });
        this.close();
      };
      const timer = setTimeout(() => fail("timeout"), 5000);
      this.cancelPending = () => settle({ status: "blocked", reason: "transport_failure" });
      port.onDisconnect.addListener(() => {
        // Reading lastError suppresses Chrome's unchecked diagnostic; do not log it.
        void chrome.runtime.lastError;
        if (this.port !== port) return;
        fail("transport_failure");
      });
      port.onMessage.addListener((message: unknown) => {
        if (this.port !== port) return;
        if (!pending) { this.close(); return; }
        const bound = parseBound(message, request, location.origin);
        if (bound === undefined) { fail("invalid_response"); return; }
        if (!this.interceptor.verifySnapshot(snapshotId)) { fail("snapshot_unavailable"); return; }
        this.binding = bound;
        settle({ status: "bound", binding: bound });
      });
      try { port.postMessage(request); } catch { fail("transport_failure"); }
    });
  }

  /** Recheck local coverage before exposing a still-current binding. */
  current(): BoundResponse | undefined {
    if (this.snapshotId === undefined || !this.interceptor.verifySnapshot(this.snapshotId)) {
      this.close();
      return undefined;
    }
    return this.binding;
  }

  close(): void {
    const port = this.port;
    const snapshot = this.snapshotId;
    const cancel = this.cancelPending;
    this.port = undefined;
    this.snapshotId = undefined;
    this.binding = undefined;
    this.cancelPending = undefined;
    cancel?.();
    if (snapshot !== undefined) this.interceptor.releaseSnapshot(snapshot);
    try { port?.disconnect(); } catch { /* Already disconnected. */ }
  }
}
