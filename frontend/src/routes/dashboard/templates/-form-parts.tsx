import { card } from "@/components/op";

// Building blocks for the template builder, drawn from the "New template" design.

const focusRing = "focus-visible:shadow-[0_0_0_1px_#E8A57E,0_0_0_4px_rgba(226,86,15,0.12)]";
const fieldCore = "w-full min-w-0 rounded-xl border-0 text-sm text-[var(--op-ink)] outline-none placeholder:text-[var(--op-muted-2)] max-sm:text-base";

/** Inset grey input, the design's default field. */
export const field = `${fieldCore} bg-[var(--op-field)] px-3 py-[11px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)] ${focusRing}`;
/** The same, nudged to amber while it still needs an answer. */
export const fieldWarn = `${fieldCore} bg-[var(--op-field)] px-3 py-[9px] shadow-[inset_0_0_0_1px_var(--op-warn-line)] ${focusRing}`;
export const fieldSlim = `${fieldCore} bg-[var(--op-field)] px-3 py-[9px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)] ${focusRing}`;
/** White input for rows that already sit on a grey panel (buttons, cards). */
export const fieldRow = `${fieldCore} bg-[var(--op-card)] px-3 py-2 shadow-[inset_0_0_0_1px_var(--op-line-4)] ${focusRing}`;

export const labelCls = "text-xs font-semibold text-[var(--op-ink-2)]";
export const hintCls = "text-xs text-[var(--op-muted)]";

export function Section({ n, title, sub, optional, children }: { n: number; title: string; sub?: string; optional?: boolean; children: React.ReactNode }) {
  return (
    <section aria-label={title} className={`${card} flex flex-col gap-3.5 px-[22px] py-5`}>
      <div>
        <h2 className="m-0 text-[17px] font-semibold tracking-[-0.01em]">
          {n}. {title}
          {optional && <span className="text-[13px] font-medium text-[var(--op-muted)]"> optional</span>}
        </h2>
        {sub && <div className="mt-0.5 text-[13px] text-[var(--op-muted)]">{sub}</div>}
      </div>
      {children}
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
      className={`min-h-8 cursor-pointer rounded-full border-0 px-3 text-xs font-semibold disabled:cursor-not-allowed disabled:bg-[var(--op-chip)] disabled:text-[var(--op-muted-2)] disabled:shadow-none ${on ? "bg-[var(--op-peach-2)] text-[var(--op-rust)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]" : "bg-[var(--op-card)] text-[var(--op-ink)] shadow-[inset_0_0_0_1px_var(--op-line-4)]"}`}
    >
      {children}
    </button>
  );
}

/** Rounded track with one selected option, like the design's category and preview switches. */
export function Segmented<T extends string>({ label, value, options, onChange, grid = false, compact = false }: { label: string; value: T; options: { id: T; label: string; off?: boolean }[]; onChange: (id: T) => void; grid?: boolean; compact?: boolean }) {
  return (
    <div role="radiogroup" aria-label={label} className={`rounded-full bg-[var(--op-field)] p-[3px] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)] ${grid ? "grid grid-cols-3" : "flex"}`}>
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          role="radio"
          aria-checked={value === o.id}
          disabled={o.off}
          onClick={() => onChange(o.id)}
          className={`cursor-pointer rounded-full border-0 font-semibold ${compact ? "min-h-7 px-2.5 text-[11px]" : "min-h-[34px] px-2 text-[13px]"} disabled:cursor-not-allowed disabled:text-[var(--op-muted-2)] ${value === o.id ? "bg-[var(--op-card)] text-[var(--op-ink)] shadow-[0_1px_2px_rgba(20,20,20,0.12)]" : "bg-transparent text-[var(--op-ink)]"}`}
        >
          {o.label}
        </button>
      ))}
    </div>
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
  return <div className={`flex flex-col gap-2 rounded-[14px] bg-[var(--op-panel)] p-3.5 shadow-[inset_0_0_0_1px_var(--op-line)] ${className}`}>{children}</div>;
}

export function Note({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-2.5 rounded-[14px] bg-[var(--op-chip)] px-3.5 py-3 text-xs leading-normal text-[var(--op-ink-2)]">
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
