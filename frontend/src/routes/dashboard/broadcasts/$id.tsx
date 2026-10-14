import { createFileRoute, Link } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { toast } from "sonner";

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
  DeliveryBar,
  RECIPIENT_STATUS_LABELS,
  RECIPIENT_STATUS_STYLES,
  type Counts,
} from "./-delivery";

export const Route = createFileRoute("/dashboard/broadcasts/$id")({
  component: BroadcastPage,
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
  created_at: string;
  completed_at: string | null;
};

type Recipient = {
  id: number;
  name: string | null;
  phone: string;
  status: string;
  message_id: string | null;
  error_code: number | null;
  error: string | null;
};

const POLL_MS = 4000;
// Statuses still move after the fan-out finishes: delivered and read arrive by
// webhook minutes later, so polling follows the recipients, not the broadcast.
const SETTLED = new Set(["COMPLETED", "FAILED"]);
// A hard stop as well as the settled check. SENT only advances when a delivery
// webhook arrives, so one recipient with their phone off — or a deployment not
// subscribed to the `messages` field at all — would otherwise keep a forgotten
// tab polling every four seconds forever. Reload to resume.
const MAX_POLLS = 150; // ~10 minutes

function BroadcastPage() {
  const { id } = Route.useParams();
  const [broadcast, setBroadcast] = useState<Broadcast | null>(null);
  const [counts, setCounts] = useState<Counts>({});
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [loadError, setLoadError] = useState("");
  const [retrying, setRetrying] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let stop = false;

    async function load() {
      try {
        const res = await fetch(`${API}/broadcasts/${id}?limit=500`, {
          credentials: "include",
        });
        const data = await res.json().catch(() => ({}));
        if (cancelled) return;
        if (!res.ok) throw new Error(formatError(data.detail, "Could not load broadcast"));
        setBroadcast(data.broadcast);
        setCounts(data.counts ?? {});
        setRecipients(data.recipients ?? []);
        setLoadError("");
        // Stop once the send has settled and nothing is still in flight.
        stop =
          SETTLED.has(data.broadcast?.status) &&
          !(data.counts?.PENDING ?? 0) &&
          !(data.counts?.IN_FLIGHT ?? 0) &&
          !(data.counts?.SENT ?? 0);
      } catch (e) {
        if (!cancelled) {
          setLoadError(e instanceof Error ? e.message : "Could not load broadcast");
        }
      }
    }

    load();
    let polls = 0;
    const timer = setInterval(() => {
      polls += 1;
      if (stop || polls > MAX_POLLS) clearInterval(timer);
      else load();
    }, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [id, tick]);

  async function onRetry(includeUnknown = false) {
    if (
      includeUnknown &&
      !window.confirm(
        `${unknown} recipient(s) were handed to WhatsApp but their outcome was ` +
          "never recorded. Meta may already have delivered them. Re-sending " +
          "could send a duplicate and will be charged again. Continue?",
      )
    ) {
      return;
    }
    setRetrying(true);
    try {
      const res = await fetch(
        `${API}/broadcasts/${id}/retry${includeUnknown ? "?include_unknown=true" : ""}`,
        {
          method: "POST",
          credentials: "include",
        },
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        toast.error(formatError(data.detail, "Could not resume the broadcast"));
        return;
      }
      toast.success(data.message ?? "Resuming");
      setTick((t) => t + 1);
    } catch {
      toast.error("Could not reach the server");
    } finally {
      setRetrying(false);
    }
  }

  const pending = counts.PENDING ?? 0;
  const unknown = counts.IN_FLIGHT ?? 0;
  const idle = broadcast ? broadcast.status !== "SENDING" : false;

  return (
    <div className="flex flex-1 flex-col gap-4 p-4 md:gap-6 md:p-6">
      <Card>
        <CardHeader className="flex flex-row items-start justify-between">
          <div>
            <CardTitle>{broadcast?.name ?? "Broadcast"}</CardTitle>
            <CardDescription>
              {broadcast ? (
                <>
                  <span className="font-mono">{broadcast.template_name}</span> ·{" "}
                  {broadcast.category} · {broadcast.language} · {broadcast.total}{" "}
                  recipients
                </>
              ) : loadError ? (
                <span className="text-destructive">{loadError}</span>
              ) : (
                "Loading…"
              )}
            </CardDescription>
          </div>
          <div className="flex items-center gap-2">
            {broadcast ? (
              <Badge
                variant="outline"
                className={BROADCAST_STATUS_STYLES[broadcast.status] ?? ""}
              >
                {broadcast.status}
              </Badge>
            ) : null}
            {pending > 0 && idle ? (
              <Button variant="outline" onClick={() => onRetry()} disabled={retrying}>
                {retrying ? "Resuming…" : `Resume ${pending} pending`}
              </Button>
            ) : null}
            {unknown > 0 && idle ? (
              <Button
                variant="outline"
                onClick={() => onRetry(true)}
                disabled={retrying}
              >
                {`Re-send ${unknown} unknown`}
              </Button>
            ) : null}
            <Button variant="outline" asChild>
              <Link to="/dashboard/broadcasts">Back</Link>
            </Button>
          </div>
        </CardHeader>
        <CardContent className="grid gap-3">
          {broadcast?.error ? (
            <p className="text-sm text-destructive">{broadcast.error}</p>
          ) : null}
          <DeliveryBar counts={counts} total={broadcast?.total ?? 0} />
          <p className="text-xs text-muted-foreground">
            <strong>Sent</strong> means Meta accepted the message.{" "}
            <strong>Delivered</strong> and <strong>read</strong> arrive later,
            by webhook.
            {unknown > 0 ? (
              <>
                {" "}
                <strong>Unknown</strong> means a send was interrupted after the
                recipient was handed to WhatsApp but before the result was
                written down — re-sending one may duplicate it.
              </>
            ) : null}
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Recipients</CardTitle>
          <CardDescription>
            Showing the first 500. A failure here is per person — the rest of
            the broadcast is unaffected.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Phone</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Detail</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {recipients.length ? (
                  recipients.map((r) => (
                    <TableRow key={r.id}>
                      <TableCell>{r.name ?? "—"}</TableCell>
                      <TableCell className="font-mono text-xs">+{r.phone}</TableCell>
                      <TableCell>
                        <Badge
                          variant="outline"
                          className={RECIPIENT_STATUS_STYLES[r.status] ?? ""}
                        >
                          {RECIPIENT_STATUS_LABELS[r.status] ?? r.status}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {r.error ? (
                          <span className="text-destructive">
                            {r.error}
                            {r.error_code ? ` (${r.error_code})` : ""}
                          </span>
                        ) : (
                          r.message_id ?? "—"
                        )}
                      </TableCell>
                    </TableRow>
                  ))
                ) : (
                  <TableRow>
                    <TableCell
                      colSpan={4}
                      className="h-24 text-center text-muted-foreground"
                    >
                      {loadError ? (
                        <span className="text-destructive">{loadError}</span>
                      ) : (
                        "Loading…"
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
