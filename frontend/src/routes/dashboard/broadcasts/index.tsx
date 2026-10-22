import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { PageHeader, PlusDisc, card, primaryBtn } from "@/components/op";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  BROADCAST_STATUS_STYLES,
  broadcastStatusLabel,
  DeliveryBar,
  type Broadcast,
  type Counts,
} from "./-delivery";

export const Route = createFileRoute("/dashboard/broadcasts/")({
  component: BroadcastsPage,
});

type Row = Broadcast & { counts: Counts };

// Poll while broadcasts are active; stop when none are in flight.
const POLL_MS = 4000;
const IN_FLIGHT = new Set(["QUEUED", "SENDING"]);

function BroadcastsPage() {
  const [broadcasts, setBroadcasts] = useState<Row[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        const res = await fetch(`${API}/broadcasts?limit=50`, {
          credentials: "include",
        });
        const data = await res.json().catch(() => ({}));
        if (cancelled) return;
        if (!res.ok) {
          throw new Error(formatError(data.detail, "Could not load broadcasts"));
        }
        setBroadcasts(data.broadcasts ?? []);
        setLoadError("");
      } catch (e) {
        if (!cancelled) {
          setLoadError(e instanceof Error ? e.message : "Could not load broadcasts");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    load();
    const timer = setInterval(load, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, []);

  const sending = broadcasts.filter((b) => IN_FLIGHT.has(b.status)).length;

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <PageHeader
        title="Campaigns"
        subtitle={`Approved templates sent to a list of contacts.${sending > 0 ? ` ${sending} still sending.` : ""}`}
      >
        <Link to="/dashboard/broadcasts/new" className={primaryBtn}>
          <PlusDisc />
          New campaign
        </Link>
      </PageHeader>
      <section className={`${card} overflow-x-auto px-2 py-1`}>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Template</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Recipients</TableHead>
                  <TableHead className="w-[280px]">Delivery</TableHead>
                  <TableHead className="w-0" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {broadcasts.length ? (
                  broadcasts.map((b) => (
                    <TableRow key={b.id}>
                      <TableCell className="font-medium">{b.name}</TableCell>
                      <TableCell className="font-mono text-xs">
                        {b.template_name}
                        <Badge variant="outline" className="ml-2">
                          {b.category}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant="outline"
                          className={BROADCAST_STATUS_STYLES[b.status] ?? ""}
                        >
                          {broadcastStatusLabel(b)}
                        </Badge>
                      </TableCell>
                      <TableCell>{b.total}</TableCell>
                      <TableCell>
                        <DeliveryBar counts={b.counts} total={b.total} />
                      </TableCell>
                      <TableCell>
                        <Button variant="ghost" size="sm" asChild>
                          <Link to="/dashboard/broadcasts/$id" params={{ id: String(b.id) }}>Open</Link>
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))
                ) : (
                  <TableRow>
                    <TableCell
                      colSpan={6}
                      className="h-24 text-center text-muted-foreground"
                    >
                      {loading ? (
                        "Loading…"
                      ) : loadError ? (
                        <span className="text-destructive">{loadError}</span>
                      ) : (
                        "No campaigns yet."
                      )}
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
      </section>
    </div>
  );
}
