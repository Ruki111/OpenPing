import { Link } from "@tanstack/react-router";
import { useState, type PointerEvent as ReactPointerEvent } from "react";
import { GalleryHorizontal, KeyRound, LayoutGrid, MessageSquareText, Package, PhoneCall, Store, Timer, type LucideIcon } from "lucide-react";

import { BackHeader, BackIcon, backBtn, card } from "@/components/op";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { TemplatePreview } from "@/components/template-preview";
import type { PreviewValues, TemplateComponents } from "@/lib/template-preview";
import {
  type ParameterFormat,
  type TemplateCategory,
  type TemplateType,
  TYPE_RULES,
  cleanTemplateName,
  useTemplateBuilder,
  variableTokens,
} from "@/stores/template-builder";

import { Extra, Icon, Note, Section, Required, field, hintCls, labelCls } from "./-form-parts";
import { LANGUAGES, languageLabel } from "./-template-meta";
import { templateChecks } from "./-template-checks";
import {
  AuthenticationFields,
  BodyFields,
  ButtonFields,
  CarouselFields,
  FooterField,
  HeaderFields,
  OfferFields,
} from "./-template-fields";

const KINDS: { type: TemplateType; label: string; sub: string; icon: LucideIcon; note?: string }[] = [
  { type: "STANDARD", icon: MessageSquareText, label: "Standard", sub: "Text, image or file, with buttons" },
  { type: "AUTHENTICATION", icon: KeyRound, label: "One-time code", sub: "Login and verification codes" },
  { type: "CAROUSEL", icon: GalleryHorizontal, label: "Carousel", sub: "2 to 10 cards people swipe", note: "Add 2 to 10 cards below the message, each with an image or video, text and up to 2 buttons." },
  { type: "LIMITED_TIME_OFFER", icon: Timer, label: "Limited-time offer", sub: "A deal with a countdown", note: "You set when the offer ends each time you send it. WhatsApp shows a live countdown, plus a copy-code button if you add one." },
  { type: "CATALOG", icon: Store, label: "Catalog", sub: "Opens your WhatsApp shop", note: "Adds a “View catalog” button that opens your WhatsApp shop. Your catalog must be connected in Meta." },
  { type: "MPM", icon: LayoutGrid, label: "Several products", sub: "Products you pick when sending", note: "You pick up to 30 products each time you send. Here you only write the intro. Meta adds a “View items” button." },
  { type: "SPM", icon: Package, label: "One product", sub: "A single product card", note: "You pick the product when you send. Here you only write the text around it. Meta adds a “View” button." },
  { type: "CALL_PERMISSION_REQUEST", icon: PhoneCall, label: "Call permission", sub: "Asks if you may call them", note: "Asks the person for permission to call them on WhatsApp. If they agree, your team can call." },
];

const CATEGORIES: { id: TemplateCategory; label: string; hint: string }[] = [
  { id: "MARKETING", label: "Marketing", hint: "Offers, news and reminders to come back." },
  { id: "UTILITY", label: "Utility", hint: "Updates about something they did, like an order or booking." },
  { id: "AUTHENTICATION", label: "Authentication", hint: "One-time codes only." },
];

export interface TemplateFormProps {
  title: string;
  subtitle: React.ReactNode;
  /** Shown next to the title, like "Not submitted". */
  badge?: React.ReactNode;
  submitLabel: string;
  saving: boolean;
  error: string;
  /** Name and language are immutable once a template exists on Meta. */
  lockIdentity?: boolean;
  notice?: string;
  /** Names already used in this language, so the form can warn before Meta does. */
  takenNames?: Set<string>;
  onSubmit: () => void;
}

const PREVIEW_MIN = 340;
const PREVIEW_MAX = 760;
const clampPreview = (w: number) => Math.min(PREVIEW_MAX, Math.max(PREVIEW_MIN, w));

export function TemplateForm({ title, subtitle, badge, submitLabel, saving, error, lockIdentity = false, notice, takenNames, onSubmit }: TemplateFormProps) {
  const s = useTemplateBuilder();
  const [previewWidth, setPreviewWidth] = useState(PREVIEW_MIN);
  const rules = TYPE_RULES[s.templateType];
  const isAuth = s.templateType === "AUTHENTICATION";

  function dragPreview(e: ReactPointerEvent<HTMLDivElement>) {
    const startX = e.clientX;
    const startWidth = previewWidth;
    e.currentTarget.setPointerCapture(e.pointerId);
    const move = (ev: PointerEvent) => setPreviewWidth(clampPreview(startWidth + startX - ev.clientX));
    const stop = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
  }

  const clean = cleanTemplateName(s.name);
  const taken = !lockIdentity && !!takenNames?.has(`${clean}:${s.language}`);
  const checks = templateChecks(s, taken);
  const failing = checks.filter((c) => !c.ok);
  const ready = failing.length === 0 && !saving;
  const kind = KINDS.find((k) => k.type === s.templateType);
  // Meta ties Authentication to one-time codes, so that choice moves between Standard and One-time
  // code. Other types keep their category rather than lose their cards or products.
  const canPickCategory = (id: TemplateCategory) =>
    isAuth || (id === "AUTHENTICATION" && s.templateType === "STANDARD") || rules.categories.includes(id);
  const pickCategory = (id: TemplateCategory) => {
    if (id === "AUTHENTICATION") return s.setTemplateType("AUTHENTICATION");
    if (isAuth) s.setTemplateType("STANDARD");
    s.setCategory(id);
  };
  const languages = LANGUAGES.includes(s.language) ? LANGUAGES : [s.language, ...LANGUAGES];

  const payload = s.buildPayload() as Omit<TemplateComponents, "type"> & { template_type: TemplateType };
  const headerToken = s.headerFormat === "TEXT" ? variableTokens(s.headerText)[0] : undefined;
  const values: PreviewValues = {
    header: headerToken ? { [headerToken]: s.headerExample } : undefined,
    body: isAuth ? { "1": "482913" } : Object.fromEntries(variableTokens(s.bodyText).map((token, i) => [token, s.bodyExamples[i] ?? ""])),
  };

  return (
    <>
      <BackHeader
        back={<Link to="/dashboard/templates" aria-label="Back to templates" className={backBtn}><BackIcon /></Link>}
        title={title}
        badge={badge}
        subtitle={subtitle}
      />

      {error && (
        <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3.5 py-2.5 text-[13px] text-[var(--op-bad)]">
          {error}
        </p>
      )}
      {notice && <Note>{notice}</Note>}

      <div className="grid items-start gap-4 lg:grid-cols-[1fr_var(--preview-w)]" style={{ "--preview-w": `${previewWidth}px` } as React.CSSProperties}>
        <div className="flex min-w-0 flex-col gap-4">
          <Section n={1} title="Choose a type" sub="Most messages are Standard.">
            <div role="radiogroup" aria-label="Type of message" className="grid min-w-0 gap-2 sm:grid-cols-2 2xl:grid-cols-4">
              {KINDS.map((k) => {
                const on = s.templateType === k.type;
                return (
                  <button
                    key={k.type}
                    type="button"
                    role="radio"
                    aria-checked={on}
                    onClick={() => s.setTemplateType(k.type)}
                    className={`flex cursor-pointer items-center gap-3 rounded-xl border p-2.5 text-left ${on ? "border-[#C2410C] bg-[var(--op-peach-2)]" : "border-[var(--op-line)] bg-transparent hover:border-[var(--op-line-3)]"}`}
                  >
                    <span className={`flex size-9 flex-none items-center justify-center rounded-[10px] ${on ? "bg-[#C2410C] text-white" : "bg-[var(--op-chip)] text-[var(--op-ink)]"}`}>
                      <k.icon aria-hidden="true" size={18} strokeWidth={1.75} />
                    </span>
                    <span className="flex min-w-0 flex-col gap-0.5">
                      <span className={`text-[13px] font-semibold ${on ? "text-[var(--op-rust)]" : "text-[var(--op-ink)]"}`}>{k.label}</span>
                      <span className="text-xs leading-snug text-[var(--op-muted)]">{k.sub}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          </Section>

          <Section n={2} title="Name it">
            <label className="flex flex-col gap-1.5">
              <span className={labelCls}>Name <Required /></span>
              <input
                value={s.name}
                disabled={lockIdentity}
                maxLength={80}
                onChange={(e) => s.setName(e.target.value)}
                placeholder="e.g. monsoon_sale_2026"
                className={`${field} disabled:opacity-60`}
              />
              <span className={`text-xs ${taken ? "text-[var(--op-bad)]" : "text-[var(--op-muted)]"}`}>
                {lockIdentity
                  ? "Fixed once the template exists. Save it under a new name to change it."
                  : !clean
                    ? "Only your team sees this. People who get the message don't."
                    : taken
                      ? `${clean} is already used. Pick another name.`
                      : `Saved as ${clean}. You can't change it after you submit.`}
              </span>
            </label>

            <div className="flex flex-col gap-1.5">
              <label htmlFor="template-category" className={labelCls}>Category</label>
              <Select value={s.category} onValueChange={(next) => pickCategory(next as TemplateCategory)}>
                <SelectTrigger id="template-category" className="w-full sm:max-w-md">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent position="popper" className="w-(--radix-select-trigger-width) rounded-xl p-1">
                  {CATEGORIES.map((c) => (
                    <SelectItem key={c.id} value={c.id} disabled={!canPickCategory(c.id)} className="rounded-lg py-2 pl-2.5">
                      {c.label}
                      {canPickCategory(c.id) ? null : <span className="text-xs text-muted-foreground">Not for {kind?.label}</span>}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <span className={hintCls}>{CATEGORIES.find((c) => c.id === s.category)?.hint}</span>
            </div>

            <Extra title="More options" hint={`Language: ${languageLabel(s.language)}`}>
              <label className="flex max-w-sm flex-col gap-1.5">
                <span className={labelCls}>Language</span>
                <input
                  list="template-languages"
                  value={s.language}
                  disabled={lockIdentity}
                  onChange={(e) => s.setLanguage(e.target.value.trim())}
                  placeholder="e.g. en_US"
                  spellCheck={false}
                  autoComplete="off"
                  className={`${field} disabled:opacity-60`}
                />
                <datalist id="template-languages">
                  {languages.map((code) => (
                    <option key={code} value={code}>{languageLabel(code, true)}</option>
                  ))}
                </datalist>
                <span className={hintCls}>{lockIdentity ? "Fixed once the template exists." : "The language your message is written in."}</span>
              </label>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {!isAuth && (
                  <label className="flex flex-col gap-1.5">
                    <span className={labelCls}>Personal detail style</span>
                    <select value={s.parameterFormat} onChange={(e) => s.setParameterFormat(e.target.value as ParameterFormat)} className={field}>
                      <option value="POSITIONAL">Numbered: {"{{1}}"}</option>
                      <option value="NAMED">Named: {"{{first_name}}"}</option>
                    </select>
                  </label>
                )}
                {s.category === "UTILITY" && (
                  <label className="flex flex-col gap-1.5">
                    <span className={labelCls}>Sub-category <span className="font-normal text-[var(--op-muted)]">optional</span></span>
                    <select value={s.subCategory || "NONE"} onChange={(e) => s.setSubCategory(e.target.value === "NONE" ? "" : e.target.value)} className={field}>
                      <option value="NONE">None</option>
                      <option value="ORDER_DETAILS">Order details</option>
                      <option value="ORDER_STATUS">Order status</option>
                    </select>
                  </label>
                )}
                <label className="flex flex-col gap-1.5">
                  <span className={labelCls}>Stop trying to deliver after <span className="font-normal text-[var(--op-muted)]">optional</span></span>
                  <input value={s.ttlSeconds} inputMode="numeric" onChange={(e) => s.setTtlSeconds(e.target.value.replace(/\D/g, ""))} placeholder="Seconds, e.g. 600" className={field} />
                </label>
              </div>
            </Extra>
          </Section>

          <Section n={3} title="Write your message" sub={isAuth ? "Meta writes this one. You choose the extras." : undefined}>
            {isAuth ? (
              <AuthenticationFields />
            ) : (
              <>
                <BodyFields />
                {s.templateType === "LIMITED_TIME_OFFER" && <OfferFields />}
                {s.templateType === "CAROUSEL" && <CarouselFields />}
                {rules.headers.length > 0 && (
                  <Extra title="Add an image, title or location" hint="Shown above your message." filled={rules.headerRequired || s.headerFormat !== "NONE"}>
                    <HeaderFields />
                  </Extra>
                )}
                {rules.buttons.length > 0 && (
                  <Extra title="Add buttons" hint="A link, phone number or quick reply people can tap." filled={s.buttons.length > 0}>
                    <ButtonFields allowed={rules.buttons} />
                  </Extra>
                )}
                {rules.footer && (
                  <Extra title="Add a footer" hint="A small line under your message, like how to opt out." filled={!!s.footerText}>
                    <FooterField />
                  </Extra>
                )}
              </>
            )}
            {kind?.note && <Note>{kind.note}</Note>}
          </Section>
        </div>

        <aside className="flex min-w-0 flex-col gap-4 lg:sticky lg:top-4">
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize the preview"
            aria-valuemin={PREVIEW_MIN}
            aria-valuemax={PREVIEW_MAX}
            aria-valuenow={previewWidth}
            tabIndex={0}
            onPointerDown={dragPreview}
            onDoubleClick={() => setPreviewWidth(PREVIEW_MIN)}
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft") setPreviewWidth((w) => clampPreview(w + 24));
              if (e.key === "ArrowRight") setPreviewWidth((w) => clampPreview(w - 24));
            }}
            className="absolute -left-3 top-0 hidden h-full w-2 cursor-col-resize touch-none rounded-full hover:bg-[var(--op-line)] focus-visible:bg-[var(--op-line)] lg:block"
          />
          <section aria-label="Preview" className={`${card} flex flex-col gap-3 p-5`}>
            <h2 className="m-0 text-sm font-medium">Preview</h2>
            <TemplatePreview components={{ ...payload, type: payload.template_type }} values={values} draft inbox />
          </section>

          <section aria-label="Before you submit" className={`${card} flex flex-col gap-3 p-5`}>
            {failing.length ? (
              <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {failing.map((c) => (
                  <li key={c.label} className="flex items-start gap-2 text-[13px] text-[var(--op-ink-2)]">
                    <span className="flex size-[18px] flex-none items-center justify-center rounded-full bg-[var(--op-warn-bg)] text-[var(--op-warn)]">
                      <Icon d="M12 7v6M12 16.5v.5" size={11} width={3} />
                    </span>
                    {c.why}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="m-0 text-[13px] text-[var(--op-ok)]">All set. Meta usually reviews it within minutes, and you'll see the result on the Templates page.</p>
            )}
            <Button onClick={onSubmit} disabled={!ready} className="h-12 w-full text-[15px] font-semibold">
              {saving ? "Sending…" : submitLabel}
            </Button>
            <Link to="/dashboard/templates" className="text-center text-[13px] font-semibold text-[var(--op-muted)] no-underline hover:text-[var(--op-ink)]">Cancel</Link>
          </section>
        </aside>
      </div>
    </>
  );
}
