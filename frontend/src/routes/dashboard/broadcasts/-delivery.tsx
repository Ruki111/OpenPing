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
  READ: "border-[#F1CDB3] bg-[#FFF5EE] text-[#9A3412]",
  DELIVERED: "border-transparent bg-[#FFE6D5] text-[#7C2D12]",
  SENT: "border-transparent bg-[#F4F4F2] text-[#3A3A3C]",
  IN_FLIGHT: "border-[#F3DFAE] bg-[#FFF8E6] text-[#8A5A00]",
  PENDING: "border-[#F3DFAE] bg-[#FFF8E6] text-[#8A5A00]",
  FAILED: "border-[#F2CFCF] bg-[#FDF0F0] text-[#A12A2A]",
  SKIPPED: "border-transparent bg-[#F4F4F2] text-[#6E6E73]",
};

export const BROADCAST_STATUS_STYLES: Record<string, string> = {
  QUEUED: "border-[#F3DFAE] bg-[#FFF8E6] text-[#8A5A00]",
  SENDING: "border-[#F1CDB3] bg-[#FFF5EE] text-[#9A3412]",
  COMPLETED: "border-[#C7E6D1] bg-[#EEF8F1] text-[#16692E]",
  FAILED: "border-[#F2CFCF] bg-[#FDF0F0] text-[#A12A2A]",
  PAUSED: "border-transparent bg-[#F4F4F2] text-[#3A3A3C]",
  CANCELLED: "border-transparent bg-[#F4F4F2] text-[#6E6E73]",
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
  READ: "bg-[#E2560F]",
  DELIVERED: "bg-[#F48B4A]",
  SENT: "bg-[#FDBA8C]",
  IN_FLIGHT: "bg-[#9A3412]",
  PENDING: "bg-[#F3DFAE]",
  FAILED: "bg-[#A12A2A]",
  SKIPPED: "bg-[#DADAD6]",
};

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
