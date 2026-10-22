// Campaign rows as returned by GET /broadcasts: counts are per recipient status from ClickHouse.
export type CampaignRow = { status: string; run_after: string; total: number; counts: Record<string, number> }

// READ implies DELIVERED implies SENT, so each level includes the stronger ones.
export function totals(rows: CampaignRow[]) {
  const sum = (key: string) => rows.reduce((n, r) => n + (r.counts[key] ?? 0), 0)
  const read = sum("READ")
  const delivered = sum("DELIVERED") + read
  const sent = sum("SENT") + delivered
  return { sent, delivered, read, failed: sum("FAILED") }
}

// Messages per day for the current Sunday–Saturday week, by when each campaign ran or is due.
export function week(rows: CampaignRow[], now = new Date()) {
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - now.getDay())
  const days = Array.from({ length: 7 }, (_, i) => ({ sent: 0, scheduled: 0, today: i === now.getDay() }))
  for (const r of rows) {
    const at = new Date(r.run_after)
    const i = Math.floor((at.getTime() - start.getTime()) / 86_400_000)
    if (i < 0 || i > 6) continue
    if (r.status === "QUEUED" && at > now) days[i].scheduled += r.total
    else days[i].sent += ["SENT", "DELIVERED", "READ", "FAILED"].reduce((n, k) => n + (r.counts[k] ?? 0), 0)
  }
  return days
}
