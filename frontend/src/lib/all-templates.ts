import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";

/** Every template, in as many requests as it takes: the API returns at most 200 at a time. */
// ponytail: loads them all because the pages filter in the browser; Meta caps an account at 6,000.
export async function allTemplates<T>(status?: string): Promise<T[]> {
  const rows: T[] = [];
  for (;;) {
    const params = new URLSearchParams({ limit: "200", offset: String(rows.length) });
    if (status) params.set("status", status);
    const res = await fetch(`${API}/templates?${params}`, { credentials: "include" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(formatError(data.detail, "Could not load templates"));
    const page: T[] = data.templates ?? [];
    rows.push(...page);
    if (!page.length || rows.length >= (data.total ?? 0)) return rows;
  }
}
