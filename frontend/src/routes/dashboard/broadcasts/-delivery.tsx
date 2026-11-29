import { RefreshCw } from "lucide-react";
/* SENT means Meta accepted the message; only delivery/read webhooks confirm receipt. */

export type Counts = Record<string, number>;

export type Broadcast = {
  id: string;
  name: string;
  template_name: string;
  category: string;
  language: string;
  status: string;
  // Why it is FAILED, PAUSED or WAITING; null otherwise.
  status_reason: string | null;
  total: number;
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
  READ: "border-[var(--op-peach-line)] bg-[var(--op-peach-2)] text-[var(--op-rust)]",
  DELIVERED: "border-transparent bg-[var(--op-peach)] text-[var(--op-rust-2)]",
  SENT: "border-transparent bg-[var(--op-chip)] text-[var(--op-ink-2)]",
  IN_FLIGHT: "border-[var(--op-warn-line)] bg-[var(--op-warn-bg)] text-[var(--op-warn)]",
  PENDING: "border-[var(--op-warn-line)] bg-[var(--op-warn-bg)] text-[var(--op-warn)]",
  FAILED: "border-[var(--op-bad-line)] bg-[var(--op-bad-bg)] text-[var(--op-bad)]",
  SKIPPED: "border-transparent bg-[var(--op-chip)] text-[var(--op-muted)]",
};

export const BROADCAST_STATUS_STYLES: Record<string, string> = {
  QUEUED: "border-[var(--op-warn-line)] bg-[var(--op-warn-bg)] text-[var(--op-warn)]",
  WAITING: "border-[var(--op-warn-line)] bg-[var(--op-warn-bg)] text-[var(--op-warn)]",
  SENDING: "border-[var(--op-peach-line)] bg-[var(--op-peach-2)] text-[var(--op-rust)]",
  COMPLETED: "border-[var(--op-ok-line)] bg-[var(--op-ok-bg)] text-[var(--op-ok)]",
  FAILED: "border-[var(--op-bad-line)] bg-[var(--op-bad-bg)] text-[var(--op-bad)]",
  PAUSED: "border-transparent bg-[var(--op-chip)] text-[var(--op-ink-2)]",
  CANCELLED: "border-transparent bg-[var(--op-chip)] text-[var(--op-muted)]",
};

// A future QUEUED is a schedule; WAITING is a backoff, retried at run_after.
export function broadcastStatusLabel(b: { status: string; run_after: string }): string {
  if (b.status === "QUEUED" && new Date(b.run_after) > new Date()) return "SCHEDULED";
  if (b.status === "COMPLETED") return "SEND FINISHED";
  return b.status;
}

const BAR_COLORS: Record<string, string> = {
  READ: "bg-[#E2560F]",
  DELIVERED: "bg-[#F48B4A]",
  SENT: "bg-[#FDBA8C]",
  IN_FLIGHT: "bg-[#9A3412]",
  PENDING: "bg-[var(--op-warn-line)]",
  FAILED: "bg-[var(--op-bad)]",
  SKIPPED: "bg-[var(--op-line-3)]",
};

// Rounded, but never 0% or 100% for a share that isn't quite that.
function percent(value: number, whole: number): string {
  const share = (100 * value) / whole;
  if (share > 0 && share < 1) return "<1%";
  if (share < 100 && share > 99) return "99%";
  return `${Math.round(share)}%`;
}

export function DeliveryBar({ counts, total }: { counts: Counts; total: number }) {
  // Counts can precede total persistence; fall back to their sum to avoid dividing by zero.
  const sum = Object.values(counts ?? {}).reduce((a, b) => a + b, 0);
  const denominator = total || sum;
  if (!denominator) return <span className="text-muted-foreground">—</span>;

  return (
    <span className="flex flex-col gap-1">
      <span className="flex h-2 w-full overflow-hidden rounded-full bg-muted">
        {RECIPIENT_STATUS_ORDER.map((status) => {
          const value = counts?.[status] ?? 0;
          if (!value) return null;
          return (
            <span
              key={status}
              className={BAR_COLORS[status]}
              style={{ width: `${(value / denominator) * 100}%` }}
              title={`${recipientStatusLabel(status).toLowerCase()}: ${value.toLocaleString()} (${percent(value, denominator)})`}
            />
          );
        })}
      </span>
      <span className="text-xs text-muted-foreground">
        {RECIPIENT_STATUS_ORDER.filter((s) => counts?.[s])
          .map((s) => `${percent(counts[s], denominator)} ${recipientStatusLabel(s).toLowerCase()}`)
          .join(" · ") || "—"}
      </span>
    </span>
  );
}

// Delivered and read counts arrive by webhook after a send, long after polling may have stopped.
export function RefreshButton({ busy, onClick, className }: { busy: boolean; onClick: () => void; className: string }) {
  return (
    <button type="button" onClick={onClick} disabled={busy} className={`${className} gap-2 disabled:opacity-60`}>
      <RefreshCw aria-hidden="true" size={15} className={busy ? "animate-spin" : ""} />
      {busy ? "Refreshing…" : "Refresh"}
    </button>
  );
}
