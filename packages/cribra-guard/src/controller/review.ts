/** Apply one explicit review decision to authoritative worker state. No commands. */
import { transition } from "../guard/machine.js";
import type { GuardState, GuardEvent, AuthorizedState, CancelledState } from "../guard/machine.js";
import type { ReviewRequest, ReviewResponse } from "./review-protocol.js";

export interface ReviewOutcome {
  readonly state: AuthorizedState | CancelledState;
  readonly response: ReviewResponse;
}

/** The authenticated port must first parse and correlate the wire request. */
export function applyReview(state: GuardState, request: ReviewRequest): ReviewOutcome | undefined {
  if (state.phase !== "awaiting_review") return undefined;
  const tx = state.transaction;
  if (tx.sessionId !== request.sessionId || tx.submissionId !== request.submissionId ||
      tx.snapshotId !== request.snapshotId || state.summary.snapshotId !== request.snapshotId) return undefined;
  let event: GuardEvent;
  switch (request.action) {
    case "approve_original":
      if (request.confirmed !== true) return undefined;
      event = { type: "approve_original", confirmation: { submissionId: tx.submissionId, snapshotId: tx.snapshotId, confirmed: true } };
      break;
    case "review_edit":
    case "cancel":
      event = { type: request.action, submissionId: tx.submissionId };
      break;
    default: return undefined;
  }
  const result = transition(state, event);
  if (result.rejection !== undefined || result.commands.length !== 0) return undefined;
  const base = { type: "review_result" as const, version: 1 as const, requestId: request.requestId,
    sessionId: request.sessionId, submissionId: request.submissionId, snapshotId: request.snapshotId,
    scanRequestId: request.scanRequestId };
  if (request.action === "approve_original" && result.state.phase === "authorized" &&
      result.state.authorization.kind === "original" && !result.state.authorization.consumed &&
      result.state.authorization.snapshotId === tx.snapshotId) {
    return { state: result.state, response: { ...base, phase: "authorized", authorizationKind: "original" } };
  }
  const reason = request.action === "review_edit" ? "user_review_edit" : "user_cancelled";
  if (request.action !== "approve_original" && result.state.phase === "cancelled" && result.state.reason === reason) {
    return { state: result.state, response: { ...base, phase: "cancelled", reason } };
  }
  return undefined;
}
