/** Metadata-only protocol for the qualification controller channel. */
import type { TransactionIdentity } from "../guard/types.js";

export const CONTROLLER_PORT = "cribra.controller.v1";
export const CONTROLLER_VERSION = 1;

export interface BeginRequest {
  readonly type: "begin";
  readonly version: 1;
  readonly requestId: string;
  readonly snapshotId: string;
  readonly adapter: { readonly id: string; readonly version: string };
}

/** documentId is browser-supplied; adapter/snapshot are content assertions. */
export interface BoundResponse {
  readonly type: "bound";
  readonly version: 1;
  readonly requestId: string;
  readonly documentId: string;
  readonly identity: TransactionIdentity;
}

export type RejectCode = "invalid_message" | "already_bound" | "session_closed";
export interface RejectedResponse {
  readonly type: "rejected";
  readonly version: 1;
  readonly code: RejectCode;
}
export type ControllerResponse = BoundResponse | RejectedResponse;

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function exact(value: Record<string, unknown>, keys: readonly string[]): boolean {
  return Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key));
}
export function opaqueId(value: unknown): value is string {
  return typeof value === "string" && /^[A-Za-z0-9_-]{1,256}$/.test(value);
}
function adapter(value: unknown): BeginRequest["adapter"] | undefined {
  if (!record(value) || !exact(value, ["id", "version"])) return undefined;
  if (value.version !== "1.0.0" || (value.id !== "cribra.native-form" && value.id !== "cribra.contenteditable")) return undefined;
  return { id: value.id, version: value.version };
}

/** Reject extra fields, including source, sender identity or approval claims. */
export function parseBegin(value: unknown): BeginRequest | undefined {
  if (!record(value) || !exact(value, ["type", "version", "requestId", "snapshotId", "adapter"])) return undefined;
  const parsedAdapter = adapter(value.adapter);
  if (value.type !== "begin" || value.version !== CONTROLLER_VERSION || !opaqueId(value.requestId) || !opaqueId(value.snapshotId) || parsedAdapter === undefined) return undefined;
  return { type: "begin", version: 1, requestId: value.requestId, snapshotId: value.snapshotId, adapter: parsedAdapter };
}

/** Runtime validation of the worker's reply, with exact correlation. */
export function parseBound(value: unknown, request: BeginRequest, expectedOrigin: string): BoundResponse | undefined {
  if (!record(value) || !exact(value, ["type", "version", "requestId", "documentId", "identity"]) || value.type !== "bound" || value.version !== 1 || value.requestId !== request.requestId || !opaqueId(value.documentId)) return undefined;
  const identity = value.identity;
  if (!record(identity) || !exact(identity, ["submissionId", "sessionId", "tabId", "frameId", "origin", "adapter", "snapshotId"])) return undefined;
  const parsedAdapter = adapter(identity.adapter);
  const tabId = identity.tabId;
  if (!opaqueId(identity.submissionId) || !opaqueId(identity.sessionId) || identity.submissionId === identity.sessionId || typeof tabId !== "number" || !Number.isSafeInteger(tabId) || tabId < 0 || identity.frameId !== 0 || identity.origin !== expectedOrigin || parsedAdapter === undefined || parsedAdapter.id !== request.adapter.id || parsedAdapter.version !== request.adapter.version || identity.snapshotId !== request.snapshotId) return undefined;
  return { type: "bound", version: 1, requestId: request.requestId, documentId: value.documentId, identity: { submissionId: identity.submissionId, sessionId: identity.sessionId, tabId, frameId: 0, origin: expectedOrigin, adapter: parsedAdapter, snapshotId: request.snapshotId } };
}
