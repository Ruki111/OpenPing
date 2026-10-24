export type InboxLiveState = "connecting" | "live" | "reconnecting" | "offline";

export type TemplateChange = { type: "templates.changed"; template: string; status: string; field: string };
export const TEMPLATES_CHANGED = "openping:templates-changed";

export function inboxSocketUrl(api: string, base: string, events?: "templates") {
  const url = new URL(`${api.replace(/\/$/, "")}/inbox/live${events ? `?events=${events}` : ""}`, base);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.toString();
}

// events="templates" listens for template status changes instead of inbox ones.
export function connectInboxLive(
  api: string,
  changed: (change?: TemplateChange) => void,
  status: (state: InboxLiveState) => void,
  events?: "templates",
) {
  let stopped = false;
  let socket: WebSocket | null = null;
  let retry: ReturnType<typeof setTimeout> | undefined;
  let watchdog: ReturnType<typeof setTimeout> | undefined;
  let failures = 0;

  function connect() {
    if (stopped || document.hidden || !navigator.onLine) {
      status("offline");
      return;
    }
    status(failures ? "reconnecting" : "connecting");
    try {
      socket = new WebSocket(inboxSocketUrl(api, window.location.href, events));
    } catch {
      reconnect();
      return;
    }
    const current = socket;
    function heartbeat() {
      clearTimeout(watchdog);
      watchdog = setTimeout(() => current.close(), 45000);
    }
    heartbeat();
    current.onmessage = (event) => {
      if (stopped || socket !== current) return;
      let data: { type?: string };
      try { data = JSON.parse(event.data); } catch { current.close(); return; }
      if (!data || typeof data !== "object") { current.close(); return; }
      heartbeat();
      if (data.type === "ping") {
        current.send(JSON.stringify({ type: "pong" }));
      } else if (data.type === "ready" || data.type === "resync") {
        failures = 0;
        status("live");
        changed();
      } else if (data.type === (events ? "templates.changed" : "inbox.changed")) {
        changed(events ? (data as TemplateChange) : undefined);
      }
    };
    current.onerror = () => current.close();
    current.onclose = () => {
      if (stopped || socket !== current) return;
      socket = null;
      clearTimeout(watchdog);
      reconnect();
    };
  }

  function reconnect() {
    if (stopped) return;
    status(document.hidden || !navigator.onLine ? "offline" : "reconnecting");
    clearTimeout(retry);
    retry = setTimeout(connect, Math.min(30000, 1000 * 2 ** Math.min(failures++, 5)) + Math.random() * 500);
  }

  function resume() {
    clearTimeout(retry);
    if (document.hidden || !navigator.onLine) {
      const current = socket;
      socket = null;
      current?.close();
      clearTimeout(watchdog);
      status("offline");
    } else if (!socket) {
      connect();
    } else {
      changed();
    }
  }

  connect();
  document.addEventListener("visibilitychange", resume);
  window.addEventListener("online", resume);
  window.addEventListener("offline", resume);
  return () => {
    stopped = true;
    clearTimeout(retry);
    clearTimeout(watchdog);
    document.removeEventListener("visibilitychange", resume);
    window.removeEventListener("online", resume);
    window.removeEventListener("offline", resume);
    socket?.close();
  };
}
