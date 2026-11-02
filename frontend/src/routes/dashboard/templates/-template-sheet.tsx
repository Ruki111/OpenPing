import { Link } from "@tanstack/react-router";
import { Dialog } from "radix-ui";

import { TemplatePreview } from "@/components/template-preview";

import { SEND_ICON, StatusChip, TemplateTile, btnLight, metaLine } from "./-template-parts";
import { EDITABLE, QUALITY, QUALITY_UNRATED, canDuplicate, canFix, canUse, explain, fixLabel, historyOf, type Template } from "./-template-meta";

// A delete confirm is a native <dialog> outside this sheet; clicks on it are not "outside" clicks.
const inConfirm = (e: Event) => (e.target as HTMLElement | null)?.closest?.("dialog") != null;

const panel = "rounded-[18px] border border-[var(--op-line)] bg-[var(--op-card)] px-4 py-3.5";

export function TemplateSheet({
  template: t,
  onClose,
  onDelete,
}: {
  template: Template;
  onClose: () => void;
  onDelete: (t: Template) => void;
}) {
  const problem = explain(t);
  const quality = t.quality_score ? QUALITY[t.quality_score] : undefined;
  const editable = EDITABLE.has(t.status);

  const editNote =
    t.status === "PENDING" || t.status === "IN_APPEAL"
      ? "You can edit once Meta finishes reviewing it."
      : canFix(t)
        ? "Fixing sends it to Meta for a fresh review. The name and language stay the same."
        : editable
          ? "Editing sends it to Meta again. The approved version keeps sending until the new one is approved. The name and language can't change."
          : "";

  return (
    <Dialog.Root open onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-[rgba(20,20,20,0.28)]" />
        <Dialog.Content
          onInteractOutside={(e) => inConfirm(e) && e.preventDefault()}
          onFocusOutside={(e) => inConfirm(e) && e.preventDefault()}
          onEscapeKeyDown={(e) => document.querySelector("dialog[open]") && e.preventDefault()}
          className="op-app fixed inset-y-3 right-3 z-50 flex w-[500px] max-w-[calc(100vw-24px)] flex-col overflow-hidden rounded-[22px] bg-[var(--op-panel)] text-sm text-[var(--op-ink)] shadow-[0_24px_60px_rgba(20,20,20,0.25)] outline-none"
        >
          <div className="flex items-start gap-3 px-5 pt-[18px] pb-2.5">
            <TemplateTile t={t} size={44} />
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <span className="flex flex-wrap items-center gap-2">
                <Dialog.Title className="m-0 font-mono text-[18px] font-semibold break-all">{t.name}</Dialog.Title>
                <StatusChip status={t.status} />
              </span>
              <Dialog.Description className="m-0 text-[13px] text-[var(--op-muted)]">{metaLine(t, true)}</Dialog.Description>
            </div>
            <button type="button" onClick={onClose} aria-label="Close" className="flex size-9 flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-[var(--op-field)] text-[var(--op-ink-2)]">
              <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><path d="m6 6 12 12M18 6 6 18" /></svg>
            </button>
          </div>

          <div className="flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-5 pt-1 pb-4">
            <div className="op-tpl-preview rounded-2xl">
              <TemplatePreview components={t.components} />
            </div>

            {problem && (
              <div className="flex flex-col gap-1.5 rounded-2xl border border-[var(--op-bad-line)] bg-[var(--op-bad-bg)] px-4 py-3.5">
                <span className="text-sm font-semibold">{problem.title}</span>
                <span className="text-[13px] leading-normal text-[var(--op-ink-2)]">{problem.plain}</span>
                <span className="text-xs leading-normal text-[var(--op-muted)]">
                  <b className="font-semibold">What to do:</b> {problem.next}
                </span>
                {problem.raw && <span className="font-mono text-[11px] break-words text-[var(--op-muted-2)]">Meta said: {problem.raw}</span>}
              </div>
            )}

            {(quality || t.status === "APPROVED") && (
              <section aria-label="Quality" className={`${panel} flex items-center gap-2 text-xs leading-snug text-[var(--op-muted)]`}>
                <span className="size-2 flex-none rounded-full" style={{ background: quality?.dot ?? "#AEAEB2" }} />
                {quality?.text ?? QUALITY_UNRATED}
              </section>
            )}

            <section aria-label="History" className={`${panel} flex flex-col gap-0.5`}>
              <span className="pb-1.5 text-[15px] font-semibold">History</span>
              {historyOf(t).map((h) => (
                <div key={h.what} className="flex items-center gap-2.5 py-1.5">
                  <span className="size-2 flex-none rounded-full" style={{ background: h.dot }} />
                  <span className="flex-1 text-[13px]">{h.what}</span>
                  <span className="text-xs text-[var(--op-muted)]">{h.when}</span>
                </div>
              ))}
            </section>

            <div className="flex flex-wrap gap-2">
              {canDuplicate(t) ? (
                <Link to="/dashboard/templates/new" search={{ from: String(t.id) }} className={btnLight} onClick={onClose}>
                  Duplicate
                </Link>
              ) : (
                <span title="This template has parts OpenPing can't copy yet" className={`${btnLight} cursor-not-allowed opacity-50`}>
                  Duplicate
                </span>
              )}
              {t.status === "APPROVED" && (
                <Link to="/dashboard/templates/$id/edit" params={{ id: String(t.id) }} className={btnLight}>
                  Edit
                </Link>
              )}
              <span className="flex-1" />
              <button type="button" onClick={() => onDelete(t)} className="min-h-8 cursor-pointer border-0 bg-transparent px-1 text-[13px] font-semibold text-[var(--op-bad)]">
                Delete
              </button>
            </div>
            {editNote && <span className="text-xs leading-snug text-[var(--op-muted)]">{editNote}</span>}
          </div>

          <div className="flex flex-none justify-end gap-2.5 border-t border-[var(--op-line)] bg-[var(--op-card)] px-5 py-3.5">
            <button type="button" onClick={onClose} className="min-h-11 cursor-pointer rounded-full border-0 bg-[var(--op-field)] px-[18px] text-sm font-semibold text-[var(--op-ink)]">
              Close
            </button>
            {canUse(t) && (
              <Link to="/dashboard/broadcasts/new" className="flex min-h-11 items-center gap-2 rounded-full bg-[#C2410C] px-5 text-sm font-semibold text-white no-underline">
                <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d={SEND_ICON} /></svg>
                Use in campaign
              </Link>
            )}
            {canFix(t) && (
              <Link to="/dashboard/templates/$id/edit" params={{ id: String(t.id) }} className="flex min-h-11 items-center rounded-full bg-[var(--op-solid)] px-5 text-sm font-semibold text-white no-underline">
                {fixLabel(t)}
              </Link>
            )}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
