import { Link } from "@tanstack/react-router";
import { useState } from "react";

import { card } from "@/components/op";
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

import { Icon, Note, Section, Segmented, Required, field, hintCls, labelCls } from "./-form-parts";
import { LANGUAGES, languageLabel } from "./-template-meta";
import { SEND_ICON } from "./-template-parts";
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

const KINDS: { type: TemplateType; label: string; sub: string; icon: string; note?: string }[] = [
  { type: "STANDARD", label: "Standard", sub: "Text, image or file, with buttons", icon: "M6.5 4h11A2.5 2.5 0 0 1 20 6.5v8a2.5 2.5 0 0 1-2.5 2.5H12l-4.5 3.5V17h-1A2.5 2.5 0 0 1 4 14.5v-8A2.5 2.5 0 0 1 6.5 4z" },
  { type: "AUTHENTICATION", label: "One-time code", sub: "Login and verification codes", icon: "M7 10.5V8a5 5 0 0 1 10 0v2.5M5.5 10.5h13v9h-13zM12 14v2" },
  { type: "CAROUSEL", label: "Carousel", sub: "2 to 10 cards people swipe", icon: "M3.5 7h4v10h-4zM10 5h4v14h-4zM16.5 7h4v10h-4z", note: "Add 2 to 10 cards below the message, each with an image or video, text and up to 2 buttons." },
  { type: "LIMITED_TIME_OFFER", label: "Limited-time offer", sub: "A deal with a countdown", icon: "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM12 7.5V12l3 2", note: "You set when the offer ends each time you send it. WhatsApp shows a live countdown, plus a copy-code button if you add one." },
  { type: "CATALOG", label: "Catalog", sub: "Opens your WhatsApp shop", icon: "M4.5 9.5 6 4.5h12l1.5 5M4.5 9.5h15M5.5 12v7.5h13V12", note: "Adds a “View catalog” button that opens your WhatsApp shop. Your catalog must be connected in Meta." },
  { type: "MPM", label: "Several products", sub: "Products you pick when sending", icon: "M4 5h7v7H4zM13 5h7v7h-7zM4 14h7v6H4zM13 14h7v6h-7z", note: "You pick up to 30 products each time you send. Here you only write the intro. Meta adds a “View items” button." },
  { type: "SPM", label: "One product", sub: "A single product card", icon: "M6 4h12v16H6zM9 15h6", note: "You pick the product when you send. Here you only write the text around it. Meta adds a “View” button." },
  { type: "CALL_PERMISSION_REQUEST", label: "Call permission", sub: "Asks if you may call them", icon: "M5 4.5h4l1.5 4-2.5 1.5a11 11 0 0 0 6 6l1.5-2.5 4 1.5v4A1.5 1.5 0 0 1 18 20.5 15.5 15.5 0 0 1 3.5 6 1.5 1.5 0 0 1 5 4.5z", note: "Asks the person for permission to call them on WhatsApp. If they agree, your team can call." },
];

const CATEGORIES: { id: TemplateCategory; label: string; hint: string }[] = [
  { id: "MARKETING", label: "Marketing", hint: "Offers, news and reminders to come back. Costs the most per message." },
  { id: "UTILITY", label: "Utility", hint: "Updates about something they did, like an order or booking. Cheaper, and sent faster." },
  { id: "AUTHENTICATION", label: "Authentication", hint: "One-time codes only. Picked for you by this kind of message." },
];

const NEXT_STEPS = [
  "Meta reviews it, usually within minutes. Sometimes it takes a few hours.",
  "You'll see it's approved or rejected on the Templates page. If it's rejected, we explain why in plain words.",
  "Once approved, pick it in a campaign or an automation.",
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

export function TemplateForm({ title, subtitle, badge, submitLabel, saving, error, lockIdentity = false, notice, takenNames, onSubmit }: TemplateFormProps) {
  const s = useTemplateBuilder();
  const [showExamples, setShowExamples] = useState(true);
  const rules = TYPE_RULES[s.templateType];
  const isAuth = s.templateType === "AUTHENTICATION";

  const clean = cleanTemplateName(s.name);
  const taken = !lockIdentity && !!takenNames?.has(`${clean}:${s.language}`);
  const checks = templateChecks(s, taken);
  const failing = checks.filter((c) => !c.ok);
  const ready = failing.length === 0 && !saving;
  const kind = KINDS.find((k) => k.type === s.templateType);
  const languages = LANGUAGES.includes(s.language) ? LANGUAGES : [s.language, ...LANGUAGES];

  const payload = s.buildPayload() as Omit<TemplateComponents, "type"> & { template_type: TemplateType };
  const headerToken = s.headerFormat === "TEXT" ? variableTokens(s.headerText)[0] : undefined;
  const values: PreviewValues | undefined = showExamples
    ? {
        header: headerToken ? { [headerToken]: s.headerExample } : undefined,
        body: isAuth ? { "1": "482913" } : Object.fromEntries(variableTokens(s.bodyText).map((token, i) => [token, s.bodyExamples[i] ?? ""])),
      }
    : undefined;

  return (
    <>
      <Link to="/dashboard/templates" className="flex min-h-[30px] items-center gap-1 self-start rounded-full bg-[var(--op-field)] pr-3 pl-2 text-[13px] font-semibold text-[var(--op-ink-2)] no-underline">
        <Icon d="m15 6-6 6 6 6" width={2.2} />
        Templates
      </Link>

      <header className="-mt-1 flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="op-display m-0 text-[34px] leading-tight font-bold tracking-[0.011em]">{title}</h1>
            {badge}
          </div>
          <div className="mt-1.5 text-[15px] text-[var(--op-muted)]">{subtitle}</div>
        </div>
        <button
          type="button"
          onClick={onSubmit}
          disabled={!ready}
          className={`flex min-h-[46px] items-center gap-2.5 rounded-full border-0 pr-[22px] pl-2 text-[15px] font-semibold ${ready ? "cursor-pointer bg-[#C2410C] text-white shadow-[0_1px_2px_rgba(124,45,18,0.2)]" : "cursor-not-allowed bg-[var(--op-field)] text-[var(--op-muted-2)]"}`}
        >
          <span className={`flex size-8 items-center justify-center rounded-full ${ready ? "bg-white/18" : "bg-[var(--op-line-4)]"}`}>
            <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="currentColor"><path d={SEND_ICON} /></svg>
          </span>
          {saving ? "Sending…" : submitLabel}
        </button>
      </header>

      {error && (
        <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3.5 py-2.5 text-[13px] text-[var(--op-bad)]">
          {error}
        </p>
      )}
      {notice && <Note>{notice}</Note>}

      <div className="flex flex-wrap items-start gap-3.5">
        <div className="flex min-w-0 flex-[1.6_1_560px] flex-col gap-3.5">
          <Section n={1} title="What kind of message?" sub="Most messages are Standard. Pick another kind only if you need what it does.">
            <div role="radiogroup" aria-label="Kind of message" className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {KINDS.map((k) => {
                const on = s.templateType === k.type;
                return (
                  <button
                    key={k.type}
                    type="button"
                    role="radio"
                    aria-checked={on}
                    onClick={() => s.setTemplateType(k.type)}
                    className={`flex cursor-pointer flex-col items-start gap-1.5 rounded-[14px] border-0 p-3 text-left text-[var(--op-ink)] ${on ? "bg-[var(--op-peach-4)] shadow-[inset_0_0_0_1.5px_#E2560F]" : "bg-[var(--op-card)] shadow-[inset_0_0_0_1px_var(--op-line)]"}`}
                  >
                    <span className={`flex size-7 items-center justify-center rounded-[9px] ${on ? "bg-[#C2410C] text-white" : "bg-[var(--op-chip)] text-[var(--op-ink-2)]"}`}>
                      <Icon d={k.icon} size={15} width={1.9} />
                    </span>
                    <span className="text-[13px] font-semibold">{k.label}</span>
                    <span className="text-[11px] leading-snug text-[var(--op-muted)]">{k.sub}</span>
                  </button>
                );
              })}
            </div>
          </Section>

          <Section n={2} title="Basics">
            <label className="flex flex-col gap-1.5">
              <span className={labelCls}>Name <Required /></span>
              <input
                value={s.name}
                disabled={lockIdentity}
                maxLength={80}
                onChange={(e) => s.setName(e.target.value)}
                placeholder="e.g. monsoon_sale_2026"
                className={`${field} font-mono text-[13px] disabled:opacity-60`}
              />
              <span className={`text-xs ${taken ? "text-[var(--op-bad)]" : "text-[var(--op-muted)]"}`}>
                {lockIdentity
                  ? "Fixed once the template exists. Save it under a new name to change it."
                  : !clean
                    ? "Only lowercase letters, numbers and underscores. We'll convert it for you."
                    : taken
                      ? `${clean} is already used. Pick another name.`
                      : `Saved as ${clean}. You can't change it after you submit.`}
              </span>
            </label>

            <div className="flex flex-col gap-1.5">
              <span className={labelCls}>Category</span>
              <Segmented
                grid
                label="Category"
                value={s.category}
                onChange={s.setCategory}
                options={CATEGORIES.map((c) => ({ id: c.id, label: c.label, off: !rules.categories.includes(c.id) }))}
              />
              <span className={hintCls}>{CATEGORIES.find((c) => c.id === s.category)?.hint} Meta can recategorize a template after approval; the list follows it.</span>
            </div>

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
                className={`${field} font-mono text-[13px] disabled:opacity-60`}
              />
              <datalist id="template-languages">
                {languages.map((code) => (
                  <option key={code} value={code}>{languageLabel(code, true)}</option>
                ))}
              </datalist>
              <span className={hintCls}>
                {lockIdentity
                  ? "Fixed once the template exists."
                  : "Pick a common one, or type any Meta language code — for example nl, th, vi or es_MX."}
              </span>
            </label>

            <span className="flex flex-wrap items-center gap-2 text-xs text-[var(--op-muted)]">
              Channel: <b className="font-semibold text-[var(--op-ink)]">WhatsApp</b>
              <span className="rounded-md bg-[var(--op-chip)] px-[7px] py-0.5 text-[11px] font-semibold text-[var(--op-ink-3)]">Instagram soon</span>
              <span className="rounded-md bg-[var(--op-chip)] px-[7px] py-0.5 text-[11px] font-semibold text-[var(--op-ink-3)]">Facebook soon</span>
            </span>

            <details>
              <summary className="cursor-pointer text-xs font-semibold text-[var(--op-rust)]">More options</summary>
              <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                {!isAuth && (
                  <label className="flex flex-col gap-1.5">
                    <span className={labelCls}>Variable style</span>
                    <select value={s.parameterFormat} onChange={(e) => s.setParameterFormat(e.target.value as ParameterFormat)} className={field}>
                      <option value="POSITIONAL">Numbered: {"{{1}}"}</option>
                      <option value="NAMED">Named: {"{{first_name}}"}</option>
                    </select>
                    <span className={hintCls}>One style per template. Meta rejects a mix of the two.</span>
                  </label>
                )}
                {s.category === "UTILITY" && (
                  <label className="flex flex-col gap-1.5">
                    <span className={labelCls}>Sub-category <span className="font-medium text-[var(--op-muted)]">optional</span></span>
                    <select value={s.subCategory || "NONE"} onChange={(e) => s.setSubCategory(e.target.value === "NONE" ? "" : e.target.value)} className={field}>
                      <option value="NONE">None</option>
                      <option value="ORDER_DETAILS">Order details</option>
                      <option value="ORDER_STATUS">Order status</option>
                    </select>
                  </label>
                )}
                <label className="flex flex-col gap-1.5">
                  <span className={labelCls}>Send time-to-live <span className="font-medium text-[var(--op-muted)]">optional</span></span>
                  <input value={s.ttlSeconds} inputMode="numeric" onChange={(e) => s.setTtlSeconds(e.target.value.replace(/\D/g, ""))} placeholder="Seconds, e.g. 600" className={field} />
                  <span className={hintCls}>How long Meta keeps retrying delivery before giving up.</span>
                </label>
              </div>
            </details>
          </Section>

          <Section n={3} title="Message" sub={isAuth ? "Meta writes this one. You choose the extras." : "What people read. Keep it short, personal and clear."}>
            {isAuth ? (
              <AuthenticationFields />
            ) : (
              <>
                {rules.headers.length > 0 && <HeaderFields />}
                <BodyFields />
                {rules.footer && <FooterField />}
                {s.templateType === "LIMITED_TIME_OFFER" && <OfferFields />}
                {s.templateType === "CAROUSEL" && <CarouselFields />}
              </>
            )}
            {kind?.note && <Note>{kind.note}</Note>}
          </Section>

          {rules.buttons.length > 0 && (
            <Section n={4} title="Buttons" optional sub="Up to 10. Quick replies always go after the others, as Meta requires. We order them for you.">
              <ButtonFields allowed={rules.buttons} />
            </Section>
          )}
        </div>

        <aside className="flex min-w-0 flex-[1_1_340px] flex-col gap-3.5">
          <section aria-label="Preview" className={`${card} flex flex-col gap-3 px-5 py-[18px]`}>
            <div className="flex items-center justify-between gap-2">
              <h2 className="m-0 text-[17px] font-semibold tracking-[-0.01em]">Preview</h2>
              <Segmented
                label="Show"
                value={showExamples ? "examples" : "vars"}
                onChange={(id) => setShowExamples(id === "examples")}
                options={[
                  { id: "examples", label: "With examples" },
                  { id: "vars", label: "With variables" },
                ]}
                compact
              />
            </div>
            <div className="op-tpl-preview rounded-2xl">
              <TemplatePreview components={{ ...payload, type: payload.template_type }} values={values} draft />
            </div>
          </section>

          <section aria-label="Before you submit" className={`${card} flex flex-col gap-0.5 px-5 pt-[18px] pb-2.5`}>
            <div className="flex items-center justify-between pb-1.5">
              <h2 className="m-0 text-[17px] font-semibold tracking-[-0.01em]">Before you submit</h2>
              <span className={`rounded-full px-[9px] py-0.5 text-xs font-bold ${failing.length ? "bg-[var(--op-warn-bg)] text-[var(--op-warn)]" : "bg-[var(--op-ok-bg)] text-[var(--op-ok)]"}`}>
                {failing.length ? `${failing.length} to fix` : "Ready"}
              </span>
            </div>
            {checks.map((c) => (
              <div key={c.label} className="flex items-start gap-2.5 py-[7px]">
                <span className={`flex size-[22px] flex-none items-center justify-center rounded-full ${c.ok ? "bg-[var(--op-ok-bg)] text-[var(--op-ok)]" : "bg-[var(--op-warn-bg)] text-[var(--op-warn)]"}`}>
                  <Icon d={c.ok ? "m5 12.5 4.5 4.5L19 7.5" : "M12 7v6M12 16.5v.5"} size={12} width={3} />
                </span>
                <span className="flex flex-col gap-px">
                  <span className={`text-[13px] font-semibold ${c.ok ? "text-[var(--op-ink-2)]" : ""}`}>{c.label}</span>
                  {!c.ok && <span className="text-xs leading-snug text-[var(--op-muted)]">{c.why}</span>}
                </span>
              </div>
            ))}
          </section>

          <section aria-label="What happens next" className="flex flex-col gap-2 rounded-[22px] bg-[var(--op-chip)] px-5 py-[18px]">
            <h2 className="m-0 text-[15px] font-semibold text-[var(--op-ink-2)]">What happens next</h2>
            {NEXT_STEPS.map((step, i) => (
              <span key={step} className="flex gap-2 text-xs leading-[1.45] text-[var(--op-ink-2)]">
                <span className="flex size-[18px] flex-none items-center justify-center rounded-full bg-[var(--op-card)] text-[10px] font-bold text-[var(--op-rust)]">{i + 1}</span>
                {step}
              </span>
            ))}
          </section>
        </aside>
      </div>
    </>
  );
}
