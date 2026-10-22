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
  broadcastStatusLabel,
  DeliveryBar,
  recipientStatusLabel,
  RECIPIENT_STATUS_STYLES,
  type Broadcast,
  type Counts,
} from "./-delivery";

export const Route = createFileRoute("/dashboard/broadcasts/$id")({
  component: BroadcastPage,
});

type Detail = Broadcast & {
  completed_at: string | null;
  reminder_template_id: number | null;
  reminder_of: number | null;
};

type Recipient = {
  id: number;
  name: string | null;
  phone: string;
  status: string;
  message_id: string | null;
  error_code: number | null;
  error: string | null;
  error_label: string | null;
};

const POLL_MS = 4000;
// Poll recipient states after fan-out ends because delivery/read webhooks can arrive later.
const SETTLED = new Set(["COMPLETED", "FAILED", "CANCELLED"]);
// Bound polling when delivery webhooks never arrive; reload to resume.
const MAX_POLLS = 150; // ~10 minutes

function BroadcastPage() {
  const { id } = Route.useParams();
  const [broadcast, setBroadcast] = useState<Detail | null>(null);
  const [counts, setCounts] = useState<Counts>({});
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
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
    await act(`retry${includeUnknown ? "?include_unknown=true" : ""}`, "Resuming");
  }

  async function onCancel() {
    if (
      !window.confirm(
        "Cancel this broadcast? Recipients not yet sent to will never be " +
          "messaged, and it cannot be resumed.",
      )
    ) {
      return;
    }
    await act("cancel", "Cancelled");
  }

  async function act(path: string, fallback: string) {
    setBusy(true);
    try {
      const res = await fetch(`${API}/broadcasts/${id}/${path}`, {
        method: "POST",
        credentials: "include",
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        toast.error(formatError(data.detail, "Could not update the broadcast"));
        return;
      }
      toast.success(data.message ?? fallback);
      setTick((t) => t + 1);
    } catch {
      toast.error("Could not reach the server");
    } finally {
      setBusy(false);
    }
  }

  const pending = counts.PENDING ?? 0;
  const unknown = counts.IN_FLIGHT ?? 0;
  const status = broadcast?.status ?? "";
  const idle = !!broadcast && status !== "SENDING" && status !== "CANCELLED";
  const scheduled =
    broadcast && status === "QUEUED" && !broadcast.sender_hold &&
    new Date(broadcast.run_after) > new Date();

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
                  {scheduled
                    ? ` · scheduled for ${new Date(broadcast.run_after).toLocaleString()}`
                    : null}
                  {broadcast.reminder_template_id
                    ? " · reminds anyone who hasn't replied 24 hours after it finishes"
                    : null}
                  {broadcast.reminder_of ? (
                    <>
                      {" · reminder for "}
                      <Link
                        className="underline"
                        to="/dashboard/broadcasts/$id"
                        params={{ id: String(broadcast.reminder_of) }}
                      >
                        the first broadcast
                      </Link>
                    </>
                  ) : null}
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
                {broadcastStatusLabel(broadcast)}
              </Badge>
            ) : null}
            {status === "QUEUED" || status === "SENDING" ? (
              <Button variant="outline" onClick={() => act("pause", "Paused")} disabled={busy}>
                Pause
              </Button>
            ) : null}
            {pending > 0 && (status === "PAUSED" || status === "FAILED") ? (
              <Button variant="outline" onClick={() => onRetry()} disabled={busy}>
                {`Resume ${pending} pending`}
              </Button>
            ) : null}
            {unknown > 0 && idle ? (
              <Button
                variant="outline"
                onClick={() => onRetry(true)}
                disabled={busy}
              >
                {`Re-send ${unknown} unknown`}
              </Button>
            ) : null}
            {status === "QUEUED" || status === "SENDING" || status === "PAUSED" ? (
              <Button variant="outline" onClick={onCancel} disabled={busy}>
                Cancel
              </Button>
            ) : null}
            {broadcast ? (
              <Button variant="outline" asChild>
                <a href={`${API}/broadcasts/${id}/export.csv`} download>
                  Export CSV
                </a>
              </Button>
            ) : null}
            <Button variant="outline" asChild>
              <Link to="/dashboard/broadcasts">Back</Link>
            </Button>
          </div>
        </CardHeader>
        <CardContent className="grid gap-3">
          <DeliveryBar counts={counts} total={broadcast?.total ?? 0} />
          <p className="text-xs text-muted-foreground">
            <strong>Sent</strong> means Meta accepted the message.{" "}
            <strong>Delivered</strong> and <strong>read</strong> arrive later,
            by webhook — and a sent message can still turn into a failure then,
            most often Meta's per-person marketing cap.
            {unknown > 0 ? (
              <>
                {" "}
                <strong>Unknown</strong> means a send was interrupted after the
                recipient was handed to WhatsApp but before the result was
                written down — re-sending one may duplicate it.
              </>
            ) : null}
            {counts.SKIPPED ? (
              <>
                {" "}
                <strong>Skipped</strong> recipients were not messaged:{" "}
                {broadcast?.reminder_of
                  ? "they replied to the first broadcast, never got it, or opted out."
                  : "they opted out after the broadcast was created."}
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
                          {recipientStatusLabel(r.status)}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-xs text-muted-foreground">
                        {r.error_label ? (
                          <span
                            className={r.status === "SKIPPED" ? "" : "text-destructive"}
                            title={r.error ?? undefined}
                          >
                            {r.error_label}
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
