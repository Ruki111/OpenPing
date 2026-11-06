import { useState } from "react";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

// Building blocks for the template builder, drawn from the "New template" design.

/** Same look as the shared Input the campaign form uses; also fits the textareas and selects here. */
const fieldCore = "w-full min-w-0 min-h-8 rounded-lg border bg-transparent px-2.5 py-1 text-sm text-[var(--op-ink)] transition-colors outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 max-sm:text-base dark:bg-input/30";

export const field = `${fieldCore} border-input`;
/** The same, nudged to amber while it still needs an answer. */
export const fieldWarn = `${fieldCore} border-[var(--op-warn-line)]`;

export const labelCls = "text-sm leading-none font-medium";
export const hintCls = "text-xs text-[var(--op-muted)]";

/** Meta's limits, which the API also enforces (services/templates.py, services/broadcasts.py). */
export const MEDIA_SIZE_NOTE: Record<string, string> = {
  IMAGE: "JPEG or PNG, up to 5 MB.",
  VIDEO: "MP4 or 3GP, up to 16 MB.",
};

export function Section({ n, title, sub, children }: { n: number; title: string; sub?: string; children: React.ReactNode }) {
  return (
    <section aria-label={title}>
      <Card>
        <CardHeader>
          <CardTitle className="op-step" data-step={n}>
            <span>{title}</span>
          </CardTitle>
          {sub && <CardDescription>{sub}</CardDescription>}
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-4">{children}</CardContent>
      </Card>
    </section>
  );
}

export function Required() {
  return <span className="text-[#C2410C]"> *</span>;
}

/** A small pill that is either on (peach) or off (white), like the header and button choices. */
export function Chip({ on, disabled, onClick, children, role = "radio" }: { on?: boolean; disabled?: boolean; onClick: () => void; children: React.ReactNode; role?: "radio" | "button" }) {
  return (
    <button
      type="button"
      role={role}
      aria-checked={role === "radio" ? !!on : undefined}
      disabled={disabled}
      onClick={onClick}
      className={`min-h-7 cursor-pointer rounded-full border-0 px-2.5 text-[13px] font-medium disabled:cursor-not-allowed disabled:bg-[var(--op-chip)] disabled:text-[var(--op-muted-2)] disabled:shadow-none ${on ? "bg-[var(--op-peach-2)] text-[var(--op-rust)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]" : "bg-[var(--op-card)] text-[var(--op-ink)] shadow-[inset_0_0_0_1px_var(--op-line-4)]"}`}
    >
      {children}
    </button>
  );
}

/** Rounded track with one selected option, like the design's category and preview switches. */
export function Segmented<T extends string>({ label, value, options, onChange, grid = false }: { label: string; value: T; options: { id: T; label: string; off?: boolean }[]; onChange: (id: T) => void; grid?: boolean }) {
  return (
    <div role="radiogroup" aria-label={label} className={`rounded-full bg-[var(--op-field)] p-[3px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)] ${grid ? "grid auto-cols-fr grid-flow-col" : "flex"}`}>
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          role="radio"
          aria-checked={value === o.id}
          disabled={o.off}
          onClick={() => onChange(o.id)}
          className={`cursor-pointer rounded-full border-0 min-h-8 px-2 text-sm font-medium disabled:cursor-not-allowed disabled:text-[var(--op-muted-2)] ${value === o.id ? "bg-[var(--op-card)] text-[var(--op-ink)] shadow-[0_1px_2px_rgba(20,20,20,0.12)]" : "bg-transparent text-[var(--op-ink)]"}`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** A closed row that opens on click. Stays open once it holds something, so nothing filled in is ever hidden. */
export function Extra({ title, hint, filled = false, children }: { title: string; hint?: string; filled?: boolean; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <details open={open || filled} onToggle={(e) => setOpen(e.currentTarget.open)} className="group rounded-xl border border-[var(--op-line)]">
      <summary className="flex cursor-pointer list-none items-center gap-2.5 px-3.5 py-3 [&::-webkit-details-marker]:hidden">
        <span className="flex size-5 flex-none items-center justify-center text-[#C2410C] transition-transform group-open:rotate-45">
          <Icon d="M12 5v14M5 12h14" size={16} />
        </span>
        <span className="min-w-0">
          <span className="block text-sm font-medium">{title}</span>
          {hint && <span className={`block ${hintCls}`}>{hint}</span>}
        </span>
      </summary>
      <div className="flex flex-col gap-4 px-3.5 pb-3.5">{children}</div>
    </details>
  );
}

export function Switch({ on, label, onChange }: { on: boolean; label: string; onChange: (on: boolean) => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={() => onChange(!on)}
      className={`relative h-7 w-[46px] flex-none cursor-pointer rounded-[14px] border-0 p-0 transition-colors ${on ? "bg-[#C2410C]" : "bg-[var(--op-line-3)]"}`}
    >
      <span className={`absolute top-[3px] size-[22px] rounded-full bg-white shadow-[0_1px_3px_rgba(20,20,20,0.25)] transition-[left] ${on ? "left-[21px]" : "left-[3px]"}`} />
    </button>
  );
}

/** Grey panel inside a card, for the extras that go with a field (examples, options). */
export function Well({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <div className={`flex flex-col gap-2 rounded-xl border border-[var(--op-line)] p-4 ${className}`}>{children}</div>;
}

export function Note({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-2.5 rounded-xl bg-[var(--op-chip)] px-3.5 py-3 text-xs leading-normal text-[var(--op-ink-2)]">
      <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--op-ink-3)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="mt-px flex-none"><path d="M12 4a8 8 0 1 1 0 16 8 8 0 0 1 0-16zM12 11v5M12 8h.01" /></svg>
      <span>{children}</span>
    </div>
  );
}

export function Icon({ d, size = 14, stroke = "currentColor", width = 2 }: { d: string; size?: number; stroke?: string; width?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={stroke} strokeWidth={width} strokeLinecap="round" strokeLinejoin="round" className="flex-none">
      <path d={d} />
    </svg>
  );
}
