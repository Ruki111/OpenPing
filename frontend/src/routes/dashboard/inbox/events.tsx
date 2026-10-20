import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { API } from "@/lib/api";
import { Button } from "@/components/ui/button";

export const Route = createFileRoute("/dashboard/inbox/events")({ component: Recovery });
type Receipt = { id: string; state: string; received_at: string; attempts: number; progress: Record<string, { state: string; reason?: string }>; archive_expired: boolean };

function Recovery() {
  const [events, setEvents] = useState<Receipt[]>([]);
  const [state, setState] = useState("QUARANTINED");
  const [error, setError] = useState("");
  const [cursor, setCursor] = useState<string | null>(null);
  const [body, setBody] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let cancelled = false;
    fetch(`${API}/webhooks/events?state=${encodeURIComponent(state)}`, { credentials: "include" }).then(async (r) => {
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not inspect webhooks");
      if (!cancelled) { setEvents(d.events); setCursor(d.next_cursor); setError(""); }
    }).catch((e: Error) => { if (!cancelled) setError(e.message); });
    return () => { cancelled = true; };
  }, [state, refresh]);
  async function inspect(id: string) {
    try {
      const r = await fetch(`${API}/webhooks/events/${id}`, { credentials: "include" });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail);
      const bytes = Uint8Array.from(atob(d.body_base64), (c) => c.charCodeAt(0));
      const raw = new TextDecoder().decode(bytes);
      try { setBody(JSON.stringify(JSON.parse(raw), null, 2)); } catch { setBody(raw); }
    } catch (e) { setError((e as Error).message); }
  }
  async function replay(id: string) {
    try {
      const r = await fetch(`${API}/webhooks/events/${id}/replay`, { method: "POST", credentials: "include" });
      if (!r.ok) throw new Error((await r.json()).detail);
      setRefresh((v) => v + 1);
    } catch (e) { setError((e as Error).message); }
  }
  async function more() {
    try {
      const r = await fetch(`${API}/webhooks/events?state=${encodeURIComponent(state)}&cursor=${cursor}`, { credentials: "include" });
      if (!r.ok) throw new Error((await r.json()).detail);
      const d = await r.json(); setEvents((old) => [...old, ...d.events]); setCursor(d.next_cursor);
    } catch (e) { setError((e as Error).message); }
  }
  return <div className="space-y-4 p-6">
    <div className="flex items-center justify-between"><h1 className="text-xl font-semibold">Webhook recovery</h1><Link to="/dashboard/inbox" className="text-sm underline">Back to inbox</Link></div>
    <p className="text-sm text-muted-foreground">Inspect retained deliveries and retry processing. Replay preserves message deduplication and never sends a reply. Requires WhatsApp management permission.</p>
    <div className="flex gap-3"><select aria-label="Processing state" value={state} onChange={(e) => setState(e.target.value)} className="rounded border bg-background p-2 text-sm"><option value="QUARANTINED">Quarantined</option><option value="RETRY">Retrying</option><option value="COMPLETE">Complete</option><option value="PENDING">Pending</option></select><Button variant="outline" onClick={() => setRefresh((v) => v + 1)}>Refresh</Button></div>
    {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    <div className="space-y-3">{events.map((receipt) => <article key={receipt.id} className="space-y-2 rounded-lg border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2"><div><p className="font-mono text-xs">{receipt.id}</p><p className="text-sm">{receipt.state} · {new Date(receipt.received_at).toLocaleString()} · {receipt.attempts} attempts</p></div><div className="flex gap-2"><Button size="sm" variant="outline" disabled={receipt.archive_expired} onClick={() => { void inspect(receipt.id); }}>Inspect raw</Button><Button size="sm" disabled={receipt.archive_expired} onClick={() => { void replay(receipt.id); }}>Replay processing</Button></div></div>
      {Object.entries(receipt.progress).filter(([, p]) => p.state !== "DONE").map(([path, p]) => <p key={path} className="break-words text-xs text-muted-foreground">{path}: {p.state} {p.reason}</p>)}
    </article>)}</div>
    {cursor && <Button variant="outline" onClick={() => { void more(); }}>Load more</Button>}
    {body !== null && <section className="rounded-lg border p-4"><div className="flex items-center justify-between"><h2 className="font-medium">Retained raw payload</h2><Button size="sm" variant="ghost" onClick={() => setBody(null)}>Close</Button></div><pre className="mt-3 max-h-[60vh] overflow-auto whitespace-pre-wrap break-all text-xs">{body}</pre></section>}
  </div>;
}
