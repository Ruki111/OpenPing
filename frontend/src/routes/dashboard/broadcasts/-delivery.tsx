/**
 * Shared vocabulary for a broadcast's delivery state.
 *
 * The recipient statuses mirror the WhatsApp Cloud API's own message status
 * webhook — sent / delivered / read / failed — because that is what actually
 * moves a row. SENT means Meta accepted the message, not that a phone got it;
 * only the webhook can say the latter, which is why the two are separate
 * columns and not one "sent" number.
 */

export type Counts = Record<string, number>;

export const RECIPIENT_STATUS_ORDER = [
  "READ",
  "DELIVERED",
  "SENT",
  "IN_FLIGHT",
  "PENDING",
  "FAILED",
  "SKIPPED",
] as const;

// IN_FLIGHT is the one state a user has to make a decision about: a fan-out
// claimed the recipient and died before recording what happened, and without a
// wamid there is no way to find out from Meta. Resume deliberately skips them.
export const RECIPIENT_STATUS_LABELS: Record<string, string> = {
  IN_FLIGHT: "UNKNOWN",
};

export const RECIPIENT_STATUS_STYLES: Record<string, string> = {
  READ: "border-transparent bg-emerald-100 text-emerald-800",
  DELIVERED: "border-transparent bg-sky-100 text-sky-800",
  SENT: "border-transparent bg-zinc-200 text-zinc-700",
  IN_FLIGHT: "border-transparent bg-purple-100 text-purple-800",
  PENDING: "border-transparent bg-amber-100 text-amber-800",
  FAILED: "border-transparent bg-red-100 text-red-800",
  SKIPPED: "border-transparent bg-zinc-100 text-zinc-500",
};

export const BROADCAST_STATUS_STYLES: Record<string, string> = {
  QUEUED: "border-transparent bg-amber-100 text-amber-800",
  SENDING: "border-transparent bg-sky-100 text-sky-800",
  COMPLETED: "border-transparent bg-emerald-100 text-emerald-800",
  FAILED: "border-transparent bg-red-100 text-red-800",
  PAUSED: "border-transparent bg-zinc-200 text-zinc-700",
  CANCELLED: "border-transparent bg-zinc-100 text-zinc-500",
};

// QUEUED covers three situations the API keeps in one status: due now, a
// schedule in the future, and a rate-limit backoff (which sets `error`).
export function broadcastStatusLabel(b: {
  status: string;
  run_after: string;
  error: string | null;
}): string {
  if (b.status === "QUEUED" && new Date(b.run_after) > new Date()) {
    return b.error ? "WAITING" : "SCHEDULED";
  }
  if (b.status === "COMPLETED") return "SEND FINISHED";
  return b.status;
}

const BAR_COLORS: Record<string, string> = {
  READ: "bg-emerald-500",
  DELIVERED: "bg-sky-500",
  SENT: "bg-zinc-400",
  IN_FLIGHT: "bg-purple-400",
  PENDING: "bg-amber-300",
  FAILED: "bg-red-500",
  SKIPPED: "bg-zinc-300",
};

export function DeliveryBar({ counts, total }: { counts: Counts; total: number }) {
  // Falls back to the sum rather than dividing by a zero `total`: a broadcast
  // row written before its recipients were is the one moment they disagree.
  const sum = Object.values(counts ?? {}).reduce((a, b) => a + b, 0);
  const denominator = total || sum;
  if (!denominator) return <span className="text-muted-foreground">—</span>;

  return (
    <span className="flex flex-col gap-1">
      <span className="flex h-2 w-full overflow-hidden rounded bg-muted">
        {RECIPIENT_STATUS_ORDER.map((status) => {
          const value = counts?.[status] ?? 0;
          if (!value) return null;
          return (
            <span
              key={status}
              className={BAR_COLORS[status]}
              style={{ width: `${(value / denominator) * 100}%` }}
              title={`${(RECIPIENT_STATUS_LABELS[status] ?? status).toLowerCase()}: ${value}`}
            />
          );
        })}
      </span>
      <span className="text-xs text-muted-foreground">
        {RECIPIENT_STATUS_ORDER.filter((s) => counts?.[s])
          .map((s) => `${counts[s]} ${(RECIPIENT_STATUS_LABELS[s] ?? s).toLowerCase()}`)
          .join(" · ") || "—"}
      </span>
    </span>
  );
}
