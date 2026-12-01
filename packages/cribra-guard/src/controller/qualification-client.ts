/** Qualification-only content client. Raw source is sent once, never retained here. */
import type { SubmissionInterceptor } from "../content/interceptor.js";
import { CONTROLLER_PORT, parseBound } from "./protocol.js";
import type { BeginRequest, BoundResponse } from "./protocol.js";
import { correlation, parseInitialResult, validSource } from "./scan-protocol.js";
import type { InitialScanResponse, ScanIdentity } from "./scan-protocol.js";
import { buildReviewRequest, parseReviewResult } from "./review-protocol.js";
import type { ReviewRequest, ReviewResponse } from "./review-protocol.js";

export type BindingResult =
  | { readonly status: "bound"; readonly binding: BoundResponse }
  | { readonly status: "blocked"; readonly reason: "busy" | "snapshot_unavailable" | "transport_failure" | "timeout" | "invalid_response" };
type LocalReason = Extract<BindingResult, { status: "blocked" }>["reason"] | "invalid_source";
export type ScanView = InitialScanResponse | ReviewResponse | { readonly phase: "scanning" | "reviewing"; readonly snapshotId: string } | { readonly phase: "blocked"; readonly snapshotId: string; readonly reason: LocalReason };

export class QualificationControllerClient {
  private port: chrome.runtime.Port | undefined;
  private snapshotId: string | undefined;
  private binding: BoundResponse | undefined;
  private cancelPending: (() => void) | undefined;
  private scanIds: ScanIdentity | undefined;
  private reviewRequest: ReviewRequest | undefined;
  private scanView: ScanView | undefined;
  private deadline: ReturnType<typeof setTimeout> | undefined;
  private monitor: ReturnType<typeof setInterval> | undefined;

  constructor(private readonly interceptor: SubmissionInterceptor) {}

  /** Explicit metadata-only binding remains available to the earlier tests. */
  begin(snapshotId: string): Promise<BindingResult> { return this.open(snapshotId, false); }

  /** Called synchronously after cancellation of a fresh captured submit. */
  start(snapshotId: string): void {
    this.close();
    this.scanView = { phase: "scanning", snapshotId };
    void this.open(snapshotId, true).catch(() => {
      if (this.scanView?.snapshotId === snapshotId) this.abort(snapshotId, "transport_failure");
    });
  }

  private open(snapshotId: string, auto: boolean): Promise<BindingResult> {
    const rejected = (reason: Extract<BindingResult, { status: "blocked" }>["reason"]): Promise<BindingResult> => {
      if (auto) this.abort(snapshotId, reason);
      return Promise.resolve({ status: "blocked", reason });
    };
    if (this.port !== undefined) return rejected("busy");
    if (!this.interceptor.verifySnapshot(snapshotId)) return rejected("snapshot_unavailable");
    const capture = this.interceptor.history().find((entry) => entry.kind === "captured" && entry.snapshotId === snapshotId);
    if (capture?.kind !== "captured") return rejected("snapshot_unavailable");
    const request: BeginRequest = { type: "begin", version: 1, requestId: crypto.randomUUID(), snapshotId, adapter: { ...capture.identity } };
    let port: chrome.runtime.Port;
    try { port = chrome.runtime.connect({ name: CONTROLLER_PORT }); }
    catch { this.interceptor.releaseSnapshot(snapshotId); return rejected("transport_failure"); }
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
        if (auto) this.abort(snapshotId, reason); else this.close();
      };
      const timer = setTimeout(() => fail("timeout"), 5000);
      this.cancelPending = () => settle({ status: "blocked", reason: "transport_failure" });
      if (auto) this.monitor = setInterval(() => {
        if (this.port === port && !this.interceptor.verifySnapshot(snapshotId)) fail("snapshot_unavailable");
      }, 200);
      port.onDisconnect.addListener(() => {
        void chrome.runtime.lastError;
        if (this.port === port) fail("transport_failure");
      });
      port.onMessage.addListener((message: unknown) => {
        if (this.port !== port) return;
        if (!pending) {
          if (auto && this.reviewRequest !== undefined && this.scanView?.phase === "reviewing") {
            const result = parseReviewResult(message, this.reviewRequest);
            if (result === undefined) { fail("invalid_response"); return; }
            if (!this.interceptor.verifySnapshot(snapshotId)) { fail("snapshot_unavailable"); return; }
            if (this.deadline !== undefined) clearTimeout(this.deadline);
            this.deadline = undefined;
            this.reviewRequest = undefined;
            if (result.phase === "cancelled") this.close();
            this.scanView = result;
            return;
          }
          if (!auto || this.scanIds === undefined || this.scanView?.phase !== "scanning") { fail("invalid_response"); return; }
          const result = parseInitialResult(message, this.scanIds);
          if (result === undefined) { fail("invalid_response"); return; }
          if (!this.interceptor.verifySnapshot(snapshotId)) { fail("snapshot_unavailable"); return; }
          if (this.deadline !== undefined) clearTimeout(this.deadline);
          this.deadline = undefined;
          this.scanIds = undefined;
          if (result.phase === "blocked") { this.close(); this.scanView = result; return; }
          this.scanView = result;
          return;
        }
        const bound = parseBound(message, request, location.origin);
        if (bound === undefined) { fail("invalid_response"); return; }
        if (!this.interceptor.verifySnapshot(snapshotId)) { fail("snapshot_unavailable"); return; }
        this.binding = bound;
        settle({ status: "bound", binding: bound });
        if (!auto) return;
        const source = this.interceptor.verifiedSource(snapshotId);
        if (source === undefined) { fail("snapshot_unavailable"); return; }
        if (!validSource(source)) { this.abort(snapshotId, "invalid_source"); return; }
        const ids = correlation(bound, crypto.randomUUID());
        this.scanIds = ids;
        this.deadline = setTimeout(() => fail("timeout"), 11_000);
        try { port.postMessage({ type: "scan_initial", version: 1, ...ids, source }); }
        catch { fail("transport_failure"); }
      });
      try { port.postMessage(request); } catch { fail("transport_failure"); }
    });
  }

  /** Qualification-only explicit choice. Never inferred from DOM events. */
  review(selection: unknown): boolean {
    const view = this.currentScan();
    const port = this.port;
    const bound = this.binding;
    if (view?.phase !== "awaiting_review" || port === undefined || bound === undefined || this.reviewRequest !== undefined) return false;
    const request = buildReviewRequest(selection, bound, view, crypto.randomUUID());
    if (request === undefined) return false;
    // Reject unavailable original consent locally; worker independently checks policy.
    if (request.action === "approve_original" && view.summary.coverage !== "complete") return false;
    if (!this.interceptor.verifySnapshot(request.snapshotId)) {
      this.abort(request.snapshotId, "snapshot_unavailable");
      return false;
    }
    this.reviewRequest = request;
    this.scanView = { phase: "reviewing", snapshotId: request.snapshotId };
    this.deadline = setTimeout(() => {
      if (this.port === port && this.reviewRequest === request) this.abort(request.snapshotId, "timeout");
    }, 5000);
    try { port.postMessage(request); }
    catch { this.abort(request.snapshotId, "transport_failure"); return false; }
    return true;
  }

  current(): BoundResponse | undefined {
    if (this.snapshotId === undefined) return undefined;
    if (!this.interceptor.verifySnapshot(this.snapshotId)) {
      if (this.scanView !== undefined) this.abort(this.snapshotId, "snapshot_unavailable");
      else this.close();
      return undefined;
    }
    return this.binding;
  }

  currentScan(): ScanView | undefined {
    if (this.port !== undefined) this.current();
    return this.scanView;
  }

  private abort(snapshotId: string, reason: LocalReason): void {
    this.close();
    this.interceptor.releaseSnapshot(snapshotId);
    this.scanView = { phase: "blocked", snapshotId, reason };
  }

  close(): void {
    const port = this.port;
    const snapshot = this.snapshotId;
    const cancel = this.cancelPending;
    this.port = undefined;
    this.snapshotId = undefined;
    this.binding = undefined;
    this.cancelPending = undefined;
    this.scanIds = undefined;
    this.reviewRequest = undefined;
    this.scanView = undefined;
    if (this.deadline !== undefined) clearTimeout(this.deadline);
    if (this.monitor !== undefined) clearInterval(this.monitor);
    this.deadline = undefined;
    this.monitor = undefined;
    cancel?.();
    if (snapshot !== undefined) this.interceptor.releaseSnapshot(snapshot);
    try { port?.disconnect(); } catch { /* Already disconnected. */ }
  }
}
