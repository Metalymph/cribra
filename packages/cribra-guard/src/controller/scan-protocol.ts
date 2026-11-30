/** Initial scan messages on the authenticated qualification port. */
import { parseScanSummary } from "../guard/types.js";
import type { ScanSummary } from "../guard/types.js";
import { opaqueId } from "./protocol.js";
import type { BoundResponse } from "./protocol.js";

export const MAX_CONTROLLER_SOURCE_LENGTH = 1_000_000;
export interface ScanIdentity {
  readonly requestId: string;
  readonly sessionId: string;
  readonly submissionId: string;
  readonly snapshotId: string;
}
export interface InitialScanRequest extends ScanIdentity {
  readonly type: "scan_initial";
  readonly version: 1;
  readonly source: string;
}
export type InitialScanResponse = ScanIdentity & {
  readonly type: "scan_result";
  readonly version: 1;
} & (
  | { readonly phase: "authorized" | "awaiting_review"; readonly summary: ScanSummary }
  | { readonly phase: "blocked"; readonly reason: "scan_failed" | "malformed_scan_response" | "timeout" | "busy" }
);

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function exact(value: Record<string, unknown>, keys: readonly string[]): boolean {
  return Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key));
}
const CORRELATION = ["requestId", "sessionId", "submissionId", "snapshotId"] as const;

/** Reject unpaired UTF-16 surrogates, even if the source would scan clean. */
export function validSource(value: unknown): value is string {
  if (typeof value !== "string" || value.length > MAX_CONTROLLER_SOURCE_LENGTH) return false;
  for (let i = 0; i < value.length; i++) {
    const unit = value.charCodeAt(i);
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = value.charCodeAt(++i);
      if (!(next >= 0xdc00 && next <= 0xdfff)) return false;
    } else if (unit >= 0xdc00 && unit <= 0xdfff) return false;
  }
  return true;
}
export function correlation(bound: BoundResponse, requestId: string): ScanIdentity {
  return { requestId, sessionId: bound.identity.sessionId, submissionId: bound.identity.submissionId, snapshotId: bound.identity.snapshotId };
}
export function parseInitialScan(value: unknown, bound: BoundResponse): InitialScanRequest | undefined {
  if (!record(value) || !exact(value, ["type", "version", ...CORRELATION, "source"]) || value.type !== "scan_initial" || value.version !== 1 || !opaqueId(value.requestId) || value.requestId === bound.requestId || !validSource(value.source)) return undefined;
  const ids = correlation(bound, value.requestId);
  if (!CORRELATION.every((key) => value[key] === ids[key])) return undefined;
  return { type: "scan_initial", version: 1, ...ids, source: value.source };
}
export function parseInitialResult(value: unknown, ids: ScanIdentity): InitialScanResponse | undefined {
  if (!record(value) || value.type !== "scan_result" || value.version !== 1 || !CORRELATION.every((key) => value[key] === ids[key])) return undefined;
  const base = { type: "scan_result" as const, version: 1 as const, ...ids };
  if (value.phase === "blocked") {
    if (!exact(value, ["type", "version", ...CORRELATION, "phase", "reason"])) return undefined;
    const reason = value.reason;
    if (reason !== "scan_failed" && reason !== "malformed_scan_response" && reason !== "timeout" && reason !== "busy") return undefined;
    return { ...base, phase: "blocked", reason };
  }
  if ((value.phase !== "authorized" && value.phase !== "awaiting_review") || !exact(value, ["type", "version", ...CORRELATION, "phase", "summary"])) return undefined;
  const summary = parseScanSummary(value.summary);
  if (summary === undefined || summary.snapshotId !== ids.snapshotId) return undefined;
  const clean = summary.coverage === "complete" && summary.findingCount === 0 && summary.candidateCount === 0;
  if ((value.phase === "authorized") !== clean) return undefined;
  return { ...base, phase: value.phase, summary };
}
