/** Browser-sender validation and bounded, in-memory session ownership. */
import { opaqueId, parseBegin } from "./protocol.js";
import type { BoundResponse, ControllerResponse, RejectCode } from "./protocol.js";

export interface SenderMetadata {
  readonly id?: string;
  readonly url?: string;
  readonly origin?: string;
  readonly tab?: { readonly id?: number };
  readonly frameId?: number;
  readonly documentId?: string;
  readonly documentLifecycle?: string;
}
export interface BrowserContext {
  readonly tabId: number;
  readonly frameId: 0;
  readonly origin: string;
  readonly documentId: string;
}

/** Qualification only: exact loopback fixture path, main frame, active document. */
export function authenticateSender(sender: SenderMetadata | undefined, extensionId: string): BrowserContext | undefined {
  if (sender === undefined || sender.id !== extensionId || sender.frameId !== 0 || sender.documentLifecycle !== "active" || !opaqueId(sender.documentId) || typeof sender.url !== "string" || sender.url.length > 4096) return undefined;
  const tabId = sender.tab?.id;
  if (typeof tabId !== "number" || !Number.isSafeInteger(tabId) || tabId < 0) return undefined;
  let url: URL;
  try { url = new URL(sender.url); } catch { return undefined; }
  if (url.protocol !== "http:" || url.hostname !== "127.0.0.1" || url.port === "" || url.username !== "" || url.password !== "" || url.pathname !== "/fixture" || sender.origin !== url.origin) return undefined;
  return { tabId, frameId: 0, origin: url.origin, documentId: sender.documentId };
}

export const MAX_SESSIONS = 64;
export interface SessionHandle {
  /** Accept one begin per connection; all later messages terminate the session. */
  begin(message: unknown): ControllerResponse;
  isActive(): boolean;
  close(): void;
}
function rejected(code: RejectCode): ControllerResponse {
  return { type: "rejected", version: 1, code };
}

/** No storage, source text, consent, scanner calls or dispatch capabilities. */
export class SessionRegistry {
  private readonly sessions = new Map<string, SessionHandle>();
  get size(): number { return this.sessions.size; }

  open(context: BrowserContext): SessionHandle | undefined {
    // Browser document identity distinguishes same-origin reloads and navigation.
    const key = `${context.tabId}:${context.frameId}:${context.documentId}`;
    if (this.sessions.has(key) || this.sessions.size >= MAX_SESSIONS) return undefined;
    const browser = { ...context };
    const sessionId = crypto.randomUUID();
    let active = true;
    let bound = false;
    const handle: SessionHandle = {
      isActive: () => active,
      begin: (message) => {
        if (!active) return rejected("session_closed");
        if (bound) { handle.close(); return rejected("already_bound"); }
        const request = parseBegin(message);
        if (request === undefined) { handle.close(); return rejected("invalid_message"); }
        bound = true;
        const response: BoundResponse = {
          type: "bound", version: 1, requestId: request.requestId,
          documentId: browser.documentId,
          identity: {
            submissionId: crypto.randomUUID(), sessionId,
            tabId: browser.tabId, frameId: browser.frameId, origin: browser.origin,
            adapter: request.adapter, snapshotId: request.snapshotId,
          },
        };
        return response;
      },
      close: () => {
        if (!active) return;
        active = false;
        if (this.sessions.get(key) === handle) this.sessions.delete(key);
      },
    };
    this.sessions.set(key, handle);
    return handle;
  }
  closeAll(): void {
    for (const session of this.sessions.values()) session.close();
  }
}
