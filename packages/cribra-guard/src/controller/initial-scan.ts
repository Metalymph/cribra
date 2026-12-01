/** Execute only the initial scan command; never emit or execute dispatch. */
import { initialGuardState, transition } from "../guard/machine.js";
import type { AuthorizedState, AwaitingReviewState } from "../guard/machine.js";
import { parseScanSummary } from "../guard/types.js";
import type { BoundResponse } from "./protocol.js";
import { correlation } from "./scan-protocol.js";
import type { InitialScanRequest, InitialScanResponse } from "./scan-protocol.js";

export type ScanSource = (source: string, snapshotId: string, current: () => boolean) => Promise<unknown>;

/** A disconnected session cannot publish a result, even if the scanner finishes later. */
export async function runInitialScan(bound: BoundResponse, request: InitialScanRequest, scan: ScanSource, current: () => boolean, retainState: (state: AuthorizedState | AwaitingReviewState) => void = () => {}): Promise<InitialScanResponse | undefined> {
  const ids = correlation(bound, request.requestId);
  const base = { type: "scan_result" as const, version: 1 as const, ...ids };
  const started = transition(initialGuardState(), { type: "begin", transaction: bound.identity });
  const command = started.commands[0];
  if (started.state.phase !== "scanning" || started.commands.length !== 1 || command?.type !== "scan" || command.stage !== "initial" || command.snapshotId !== ids.snapshotId || command.submissionId !== ids.submissionId || !current()) return undefined;
  let value: unknown;
  try { value = await scan(request.source, command.snapshotId, current); }
  catch {
    if (!current()) return undefined;
    const failed = transition(started.state, { type: "scan_failed", stage: "initial", submissionId: ids.submissionId, reason: "scanner_error" });
    if (failed.state.phase !== "blocked" || failed.commands.length !== 0) return undefined;
    return { ...base, phase: "blocked", reason: "scan_failed" };
  }
  if (!current()) return undefined;
  const summary = parseScanSummary(value);
  if (summary === undefined || summary.snapshotId !== command.snapshotId) {
    const failed = transition(started.state, { type: "scan_failed", stage: "initial", submissionId: ids.submissionId, reason: "malformed_response" });
    if (failed.state.phase !== "blocked" || failed.commands.length !== 0) return undefined;
    return { ...base, phase: "blocked", reason: "malformed_scan_response" };
  }
  const result = transition(started.state, { type: "scan_succeeded", stage: "initial", submissionId: ids.submissionId, summary });
  if (result.rejection !== undefined || result.commands.length !== 0) return undefined;
  if (result.state.phase !== "authorized" && result.state.phase !== "awaiting_review") return undefined;
  if (!current()) return undefined;
  retainState(result.state);
  return { ...base, phase: result.state.phase, summary };
}
