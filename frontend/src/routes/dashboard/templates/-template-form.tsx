import { Link } from "@tanstack/react-router";

import { BackHeader, BackIcon, backBtn, card } from "@/components/op";
import { Button } from "@/components/ui/button";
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

import { Extra, Icon, Note, Section, Segmented, Required, field, hintCls, labelCls } from "./-form-parts";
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

export function TemplateForm({ title, subtitle, badge, submitLabel, saving, error, lockIdentity = false, notice, takenNames, onSubmit }: TemplateFormProps) {
  const s = useTemplateBuilder();
  const rules = TYPE_RULES[s.templateType];
  const isAuth = s.templateType === "AUTHENTICATION";

  const clean = cleanTemplateName(s.name);
  const taken = !lockIdentity && !!takenNames?.has(`${clean}:${s.language}`);
  const checks = templateChecks(s, taken);
  const failing = checks.filter((c) => !c.ok);
  const ready = failing.length === 0 && !saving;
  const kind = KINDS.find((k) => k.type === s.templateType);
  const categories = CATEGORIES.filter((c) => rules.categories.includes(c.id));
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

      <div className="grid items-start gap-4 lg:grid-cols-[1fr_340px]">
        <div className="flex min-w-0 flex-col gap-4">
          <Section n={1} title="Name it">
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

            {categories.length > 1 && (
              <div className="flex flex-col gap-1.5">
                <span className={labelCls}>What is it for?</span>
                <Segmented
                  grid
                  label="What is it for?"
                  value={s.category}
                  onChange={s.setCategory}
                  options={categories.map((c) => ({ id: c.id, label: c.label }))}
                />
                <span className={hintCls}>{categories.find((c) => c.id === s.category)?.hint}</span>
              </div>
            )}

            <Extra title="More options" hint={`${kind?.label} message · ${languageLabel(s.language)}`} filled={s.templateType !== "STANDARD"}>
              <div className="flex flex-col gap-1.5">
                <span className={labelCls}>Type of message</span>
                <span className={hintCls}>Most messages are Standard. Change this only if you need a one-time code, carousel, offer or products.</span>
                <div role="radiogroup" aria-label="Type of message" className="mt-1 grid min-w-0 gap-2 sm:grid-cols-2">
                  {KINDS.map((k) => {
                    const on = s.templateType === k.type;
                    return (
                      <button
                        key={k.type}
                        type="button"
                        role="radio"
                        aria-checked={on}
                        onClick={() => s.setTemplateType(k.type)}
                        className={`flex cursor-pointer items-center gap-3 rounded-2xl border p-3.5 text-left ${on ? "border-[#C2410C] bg-[var(--op-peach-2)] shadow-[0_0_0_3px_rgba(226,86,15,0.12)]" : "border-[var(--op-line)] bg-[var(--op-card)] hover:border-[var(--op-line-3)]"}`}
                      >
                        <span className={`flex size-9 flex-none items-center justify-center rounded-xl ${on ? "bg-[#C2410C] text-white" : "bg-[var(--op-peach)] text-[#C2410C]"}`}>
                          <Icon d={k.icon} size={17} width={1.8} />
                        </span>
                        <span className="min-w-0">
                          <span className="block text-[14px] font-semibold text-[var(--op-ink)]">{k.label}</span>
                          <span className="block text-[12px] text-[var(--op-muted)]">{k.sub}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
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

          <Section n={2} title="Write your message" sub={isAuth ? "Meta writes this one. You choose the extras." : undefined}>
            {isAuth ? (
              <AuthenticationFields />
            ) : (
              <>
                <BodyFields />
                {s.templateType === "LIMITED_TIME_OFFER" && <OfferFields />}
                {s.templateType === "CAROUSEL" && <CarouselFields />}
                {rules.headers.length > 0 && (
                  <Extra title="Add an image or title" hint="Shown above your message." filled={rules.headerRequired || s.headerFormat !== "NONE"}>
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
          <section aria-label="Preview" className={`${card} flex flex-col gap-3 p-5`}>
            <h2 className="m-0 text-sm font-medium">Preview</h2>
            <div className="op-tpl-preview rounded-2xl">
              <TemplatePreview components={{ ...payload, type: payload.template_type }} values={values} draft />
            </div>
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
