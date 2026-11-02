import { TEMPLATE_TYPE_LABELS } from "@/stores/template-builder";

import { categoryLabel, languageLabel, look, statusLook, type Template } from "./-template-meta";

export function TemplateTile({ t, size = 40 }: { t: Template; size?: number }) {
  const k = look(t);
  return (
    <span
      aria-hidden="true"
      style={{ width: size, height: size, borderRadius: size >= 44 ? 14 : 12 }}
      className={`flex flex-none items-center justify-center ${k.tile}`}
    >
      <svg width={size >= 44 ? 20 : 18} height={size >= 44 ? 20 : 18} viewBox="0 0 24 24" fill="none" stroke={k.ink} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <path d={k.icon} />
      </svg>
    </span>
  );
}

export function StatusChip({ status }: { status: string }) {
  const s = statusLook(status);
  return (
    <span className={`flex-none rounded-md px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap ${s.tone}`}>
      {s.label}
    </span>
  );
}

/** "Marketing · English · Carousel". The list leaves out a type that adds nothing. */
export function metaLine(t: Template, full = false) {
  const type = t.components?.type ?? "STANDARD";
  const parts = [categoryLabel(t.category), languageLabel(t.language)];
  if (full) parts.push(TEMPLATE_TYPE_LABELS[type]);
  else if (type !== "STANDARD" && type !== "AUTHENTICATION") parts.push(TEMPLATE_TYPE_LABELS[type]);
  return parts.join(" · ");
}

export const btnLight =
  "flex min-h-8 cursor-pointer items-center rounded-full border border-[var(--op-line-4)] bg-[var(--op-card)] px-3 text-[13px] font-semibold text-[var(--op-ink)] no-underline";

export const SEND_ICON = "M3.5 11.2 20 4l-6.6 16.3-2.6-6.9z";
