/** Source-free review decisions. The qualification hook is not production UI. */
import { opaqueId } from "./protocol.js";
import type { BoundResponse } from "./protocol.js";
import { correlation } from "./scan-protocol.js";
import type { ScanIdentity } from "./scan-protocol.js";

export type ReviewAction = "approve_original" | "review_edit" | "cancel";
type Choice =
  | { readonly action: "approve_original"; readonly confirmed: true }
  | { readonly action: "review_edit" | "cancel" };
export type ReviewRequest = ScanIdentity & Choice & {
  readonly type: "review_decision";
  readonly version: 1;
  readonly scanRequestId: string;
};
export type ReviewResponse = ScanIdentity & {
  readonly type: "review_result";
  readonly version: 1;
  readonly scanRequestId: string;
} & (
  | { readonly phase: "authorized"; readonly authorizationKind: "original" }
  | { readonly phase: "cancelled"; readonly reason: "user_review_edit" | "user_cancelled" }
);

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function exact(value: Record<string, unknown>, keys: readonly string[]): boolean {
  return Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key));
}
const IDS = ["requestId", "sessionId", "submissionId", "snapshotId"] as const;
const BASE = ["type", "version", ...IDS, "scanRequestId"] as const;

/** The worker obtains the expected scan request and browser binding from its own port. */
export function parseReviewRequest(value: unknown, bound: BoundResponse, scanRequestId: string): ReviewRequest | undefined {
  if (!record(value) || value.type !== "review_decision" || value.version !== 1 ||
      !opaqueId(scanRequestId) || scanRequestId === bound.requestId ||
      !opaqueId(value.requestId) || value.requestId === bound.requestId || value.requestId === scanRequestId ||
      value.scanRequestId !== scanRequestId) return undefined;
  const ids = correlation(bound, value.requestId);
  if (!IDS.every((key) => value[key] === ids[key])) return undefined;
  const base = { type: "review_decision" as const, version: 1 as const, ...ids, scanRequestId };
  if (value.action === "approve_original") {
    if (!exact(value, [...BASE, "action", "confirmed"]) || value.confirmed !== true) return undefined;
    return { ...base, action: "approve_original", confirmed: true };
  }
  if ((value.action !== "review_edit" && value.action !== "cancel") || !exact(value, [...BASE, "action"])) return undefined;
  return { ...base, action: value.action };
}

/** UI must echo the specific review it displayed, not the current snapshot implicitly. */
export function buildReviewRequest(selection: unknown, bound: BoundResponse, scan: ScanIdentity, requestId: string): ReviewRequest | undefined {
  const expected = correlation(bound, scan.requestId);
  if (!IDS.every((key) => scan[key] === expected[key])) return undefined;
  if (!record(selection) || !IDS.every((key) => selection[key] === scan[key])) return undefined;
  const action = selection.action;
  if (action === "approve_original") {
    if (!exact(selection, [...IDS, "action", "confirmed"]) || selection.confirmed !== true) return undefined;
  } else if ((action !== "review_edit" && action !== "cancel") || !exact(selection, [...IDS, "action"])) return undefined;
  return parseReviewRequest({
    type: "review_decision", version: 1, ...correlation(bound, requestId), scanRequestId: scan.requestId,
    action, ...(action === "approve_original" ? { confirmed: true } : {}),
  }, bound, scan.requestId);
}

export function parseReviewResult(value: unknown, request: ReviewRequest): ReviewResponse | undefined {
  if (!record(value) || value.type !== "review_result" || value.version !== 1 ||
      value.scanRequestId !== request.scanRequestId || !IDS.every((key) => value[key] === request[key])) return undefined;
  const base = { type: "review_result" as const, version: 1 as const, requestId: request.requestId,
    sessionId: request.sessionId, submissionId: request.submissionId, snapshotId: request.snapshotId,
    scanRequestId: request.scanRequestId };
  if (request.action === "approve_original") {
    if (!exact(value, [...BASE, "phase", "authorizationKind"]) || value.phase !== "authorized" || value.authorizationKind !== "original") return undefined;
    return { ...base, phase: "authorized", authorizationKind: "original" };
  }
  const reason = request.action === "review_edit" ? "user_review_edit" : "user_cancelled";
  if (!exact(value, [...BASE, "phase", "reason"]) || value.phase !== "cancelled" || value.reason !== reason) return undefined;
  return { ...base, phase: "cancelled", reason };
}
