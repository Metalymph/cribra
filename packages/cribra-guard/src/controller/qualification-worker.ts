/** Content-qualification entry only. Production keeps its existing worker. */
import "../service-worker.js";
import { CONTROLLER_PORT } from "./protocol.js";
import { authenticateSender, SessionRegistry } from "./session.js";

const registry = new SessionRegistry();
chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== CONTROLLER_PORT) { port.disconnect(); return; }
  const context = authenticateSender(port.sender, chrome.runtime.id);
  const session = context === undefined ? undefined : registry.open(context);
  if (session === undefined) { port.disconnect(); return; }
  port.onDisconnect.addListener(() => { session.close(); });
  port.onMessage.addListener((message: unknown) => {
    try {
      const result = session.begin(message);
      port.postMessage(result);
      if (result.type === "rejected") {
        session.close();
        port.disconnect();
      }
    } catch {
      session.close();
      try { port.disconnect(); } catch { /* Already disconnected. */ }
    }
  });
});
chrome.runtime.onSuspend.addListener(() => registry.closeAll());
