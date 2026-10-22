/* SENT means Meta accepted the message; only delivery/read webhooks confirm receipt. */

export type Counts = Record<string, number>;

export type Broadcast = {
  id: number;
  name: string;
  template_name: string;
  category: string;
  language: string;
  status: string;
  total: number;
  sender_hold: boolean;
  run_after: string;
  created_at: string;
};

export const RECIPIENT_STATUS_ORDER = [
  "READ",
  "DELIVERED",
  "SENT",
  "IN_FLIGHT",
  "PENDING",
  "FAILED",
  "SKIPPED",
] as const;

// IN_FLIGHT has an uncertain outcome after a worker crash; Resume skips it to prevent duplicate
// sends.
const RECIPIENT_STATUS_LABELS: Record<string, string> = {
  IN_FLIGHT: "UNKNOWN",
};

export function recipientStatusLabel(status: string): string {
  return RECIPIENT_STATUS_LABELS[status] ?? status;
}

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

// QUEUED includes due jobs, future schedules, and backoffs (sender_hold set).
export function broadcastStatusLabel(b: {
  status: string;
  run_after: string;
  sender_hold: boolean;
}): string {
  if (b.status === "QUEUED" && new Date(b.run_after) > new Date()) {
    return b.sender_hold ? "WAITING" : "SCHEDULED";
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
  // Counts can precede total persistence; fall back to their sum to avoid dividing by zero.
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
              title={`${recipientStatusLabel(status).toLowerCase()}: ${value}`}
            />
          );
        })}
      </span>
      <span className="text-xs text-muted-foreground">
        {RECIPIENT_STATUS_ORDER.filter((s) => counts?.[s])
          .map((s) => `${counts[s]} ${recipientStatusLabel(s).toLowerCase()}`)
          .join(" · ") || "—"}
      </span>
    </span>
  );
}
