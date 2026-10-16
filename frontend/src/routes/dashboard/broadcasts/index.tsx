import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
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
  type Counts,
} from "./-delivery";

export const Route = createFileRoute("/dashboard/broadcasts/")({
  component: BroadcastsPage,
});

type Broadcast = {
  id: number;
  name: string;
  template_name: string;
  category: string;
  language: string;
  status: string;
  total: number;
  error: string | null;
  run_after: string;
  created_at: string;
  counts: Counts;
};

// A broadcast that is still fanning out changes under the page. Polling is
// how the list stays honest without a websocket for a thing that finishes in
// seconds; it stops the moment nothing is in flight.
const POLL_MS = 4000;
const IN_FLIGHT = new Set(["QUEUED", "SENDING"]);

function BroadcastsPage() {
  const [broadcasts, setBroadcasts] = useState<Broadcast[]>([]);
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
          // Reporting the failure rather than rendering an empty table: "no
          // broadcasts" and "could not load" look identical otherwise.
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
    <div className="flex flex-1 flex-col gap-4 p-4 md:gap-6 md:p-6">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <div>
            <CardTitle>Broadcasts</CardTitle>
            <CardDescription>
              Approved templates sent to a list of contacts.
              {sending > 0 ? ` ${sending} still sending.` : null}
            </CardDescription>
          </div>
          <Button asChild>
            <Link to="/dashboard/broadcasts/new">New broadcast</Link>
          </Button>
        </CardHeader>
        <CardContent>
          <div className="border">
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
                        <span className="flex flex-col gap-0.5">
                          <Badge
                            variant="outline"
                            className={BROADCAST_STATUS_STYLES[b.status] ?? ""}
                          >
                            {broadcastStatusLabel(b)}
                          </Badge>
                          {b.error ? (
                            <span className="text-xs text-destructive">{b.error}</span>
                          ) : null}
                        </span>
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
                        "No broadcasts yet."
                      )}
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
