import { useRef, useState } from "react";
import { toast } from "sonner";

import { API } from "@/lib/api";
import {
  BUTTON_TYPE_LIMITS,
  type ButtonType,
  type CardHeaderFormat,
  type HeaderFormat,
  type OtpType,
  TYPE_RULES,
  nextVariable,
  useTemplateBuilder,
  variableTokens,
} from "@/stores/template-builder";

import { Chip, Icon, Switch, Well, field, fieldRow, fieldSlim, fieldWarn, hintCls, labelCls, Required } from "./-form-parts";

const SAMPLE_ACCEPT: Record<string, string> = {
  IMAGE: "image/jpeg,image/png",
  VIDEO: "video/mp4,video/3gpp",
  DOCUMENT: "application/pdf",
};

const HEADER_LABELS: Record<HeaderFormat, string> = {
  NONE: "None",
  TEXT: "Text",
  IMAGE: "Image",
  VIDEO: "Video",
  DOCUMENT: "Document",
  LOCATION: "Location",
};

const EXAMPLE_HINTS = ["e.g. Priya", "e.g. 40%", "e.g. Friday"];

export const BUTTON_LABELS: Record<ButtonType, string> = {
  QUICK_REPLY: "Quick reply",
  URL: "Website",
  PHONE_NUMBER: "Phone call",
  COPY_CODE: "Copy code",
  FLOW: "WhatsApp Flow",
  VOICE_CALL: "Voice call",
};

const BUTTON_ICONS: Record<ButtonType, string> = {
  QUICK_REPLY: "M9 7 4 12l5 5M4 12h11a5 5 0 0 1 5 5v1",
  URL: "M14 4h6v6M20 4l-9 9M18 13v6H5V6h6",
  PHONE_NUMBER: "M5 4.5h4l1.5 4-2.5 1.5a11 11 0 0 0 6 6l1.5-2.5 4 1.5v4A1.5 1.5 0 0 1 18 20.5 15.5 15.5 0 0 1 3.5 6 1.5 1.5 0 0 1 5 4.5z",
  COPY_CODE: "M9 9h10v10H9zM5 15V5h10",
  FLOW: "M7.5 3.5h9a3 3 0 0 1 3 3v11a3 3 0 0 1-3 3h-9a3 3 0 0 1-3-3v-11a3 3 0 0 1 3-3zM8.5 8.5h7M8.5 12h7M8.5 15.5h4",
  VOICE_CALL: "M5 4.5h4l1.5 4-2.5 1.5a11 11 0 0 0 6 6l1.5-2.5 4 1.5v4A1.5 1.5 0 0 1 18 20.5 15.5 15.5 0 0 1 3.5 6 1.5 1.5 0 0 1 5 4.5z",
};

const smallChip =
  "min-h-7 cursor-pointer rounded-full border-0 bg-[var(--op-peach-2)] px-2.5 text-xs font-semibold text-[var(--op-rust)] shadow-[inset_0_0_0_1px_var(--op-peach-line)] disabled:cursor-not-allowed disabled:opacity-50";

const removeBtn = "flex size-[30px] flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-transparent text-[var(--op-muted-2)] hover:bg-[var(--op-chip)]";

function RemoveButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} aria-label={label} className={removeBtn}>
      <Icon d="m6 6 12 12M18 6 6 18" width={2.2} />
    </button>
  );
}

// Meta reviews a sample asset, so the file is uploaded to obtain the handle it asks for.
function MediaSample({ format, handle, onHandle }: { format: string; handle: string; onHandle: (handle: string) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function upload(file: File) {
    setBusy(true);
    setError(null);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch(`${API}/templates/media`, { method: "POST", credentials: "include", body: form });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detail = data?.detail;
        throw new Error(typeof detail === "string" ? detail : (detail?.message ?? "Upload failed"));
      }
      onHandle(data.handle);
      toast.success(`Sample added: ${file.name}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="op-soon flex items-center gap-3 rounded-[14px] px-3.5 py-3">
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="text-[13px] font-semibold">Sample {format.toLowerCase()}</span>
          <span className={hintCls}>Meta needs a sample to review. You can use a different one each time you send.</span>
        </span>
        <input
          ref={input}
          type="file"
          hidden
          accept={SAMPLE_ACCEPT[format] ?? ""}
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) void upload(file);
            e.target.value = "";
          }}
        />
        <button
          type="button"
          disabled={busy}
          onClick={() => input.current?.click()}
          className="min-h-8 flex-none cursor-pointer rounded-full border border-[var(--op-line-4)] bg-[var(--op-card)] px-3 text-[13px] font-semibold text-[var(--op-ink)] disabled:opacity-60"
        >
          {busy ? "Uploading…" : handle ? "Replace" : "Upload a sample"}
        </button>
      </div>
      {error && <span role="alert" className="text-xs text-[var(--op-bad)]">{error}</span>}
      <details className="text-xs text-[var(--op-muted)]">
        <summary className="cursor-pointer">Paste a sample handle instead</summary>
        <input value={handle} onChange={(e) => onHandle(e.target.value)} placeholder="e.g. 4:aW1hZ2U..." aria-label="Sample handle" className={`${fieldSlim} mt-1.5 font-mono text-[13px]`} />
      </details>
    </div>
  );
}

export function HeaderFields() {
  const s = useTemplateBuilder();
  const rules = TYPE_RULES[s.templateType];
  const tokens = variableTokens(s.headerText);
  const isMedia = ["IMAGE", "VIDEO", "DOCUMENT"].includes(s.headerFormat);

  return (
    <div className="flex flex-col gap-1.5">
      <span className={labelCls}>
        Header {rules.headerRequired ? <Required /> : <span className="font-medium text-[var(--op-muted)]">optional</span>}
      </span>
      <div role="radiogroup" aria-label="Header" className="flex flex-wrap gap-1.5">
        {rules.headers.map((format) => (
          <Chip key={format} on={s.headerFormat === format} onClick={() => s.setHeaderFormat(format)}>
            {HEADER_LABELS[format]}
          </Chip>
        ))}
      </div>

      {s.headerFormat === "TEXT" && (
        <div className="flex flex-col gap-1.5">
          <input value={s.headerText} maxLength={60} onChange={(e) => s.setHeaderText(e.target.value)} placeholder="A short title" aria-label="Header text" className={field} />
          <div className="flex items-center justify-between">
            <button
              type="button"
              disabled={tokens.length >= 1}
              onClick={() => s.setHeaderText(`${s.headerText}${s.headerText ? " " : ""}${nextVariable(s.headerText, s.parameterFormat)}`)}
              className={smallChip}
            >
              + Add a variable
            </button>
            <span className={hintCls}>{s.headerText.length} / 60</span>
          </div>
          {tokens.length > 0 && (
            <input value={s.headerExample} onChange={(e) => s.setHeaderExample(e.target.value)} placeholder="Example for the header variable" aria-label="Header example" className={s.headerExample.trim() ? fieldSlim : fieldWarn} />
          )}
        </div>
      )}

      {isMedia && <MediaSample format={s.headerFormat} handle={s.headerExample} onHandle={s.setHeaderExample} />}

      {s.headerFormat === "LOCATION" && <span className={hintCls}>Latitude, longitude, name and address are provided when the template is sent.</span>}
    </div>
  );
}

export function BodyFields() {
  const s = useTemplateBuilder();
  const max = TYPE_RULES[s.templateType].bodyMax;
  const tokens = variableTokens(s.bodyText);
  const named = s.parameterFormat === "NAMED";

  return (
    <>
      <div className="flex flex-col gap-1.5">
        <div className="flex items-center justify-between">
          <label htmlFor="body" className={labelCls}>Message <Required /></label>
          <button
            type="button"
            onClick={() => s.setBodyText(`${s.bodyText.replace(/\s*$/, "")}${s.bodyText.trim() ? " " : ""}${nextVariable(s.bodyText, s.parameterFormat)}`)}
            className={smallChip}
          >
            + Add a variable
          </button>
        </div>
        <textarea
          id="body"
          rows={5}
          value={s.bodyText}
          maxLength={max}
          onChange={(e) => s.setBodyText(e.target.value)}
          placeholder={named ? "Hi {{first_name}}, …" : "Hi {{1}}, …"}
          className={`${field} resize-y leading-normal`}
        />
        <span className={`flex justify-between gap-3 ${hintCls}`}>
          <span>Variables like {named ? "{{first_name}}" : "{{1}}"} get filled in for each person. Use *bold* and _italic_.</span>
          <span className={`flex-none ${s.bodyText.length > max * 0.95 ? "text-[var(--op-bad)]" : ""}`}>{s.bodyText.length.toLocaleString()} / {max.toLocaleString()}</span>
        </span>
      </div>

      {tokens.length > 0 && (
        <Well>
          <span className="text-[13px] font-semibold">
            Examples for Meta&apos;s review <span className="font-medium text-[var(--op-muted)]">· required</span>
          </span>
          {tokens.map((token, index) => {
            const value = s.bodyExamples[index] ?? "";
            return (
              <label key={token} className="flex items-center gap-2.5">
                <span className="min-w-[54px] max-w-[40%] flex-none truncate font-mono text-xs font-semibold text-[var(--op-rust)]">{`{{${token}}}`}</span>
                <input value={value} onChange={(e) => s.setBodyExample(index, e.target.value)} placeholder={EXAMPLE_HINTS[index] ?? "An example"} aria-label={`Example for ${token}`} className={value.trim() ? fieldSlim : fieldWarn} />
              </label>
            );
          })}
          <span className={hintCls}>Use realistic examples. Meta rejects templates with missing or placeholder examples.</span>
        </Well>
      )}
    </>
  );
}

export function FooterField() {
  const s = useTemplateBuilder();
  return (
    <label className="flex flex-col gap-1.5">
      <span className={labelCls}>Footer <span className="font-medium text-[var(--op-muted)]">optional</span></span>
      <input value={s.footerText} maxLength={60} onChange={(e) => s.setFooterText(e.target.value)} placeholder="e.g. Reply STOP to opt out" className={field} />
      <span className={`text-right ${hintCls}`}>{s.footerText.length} / 60</span>
    </label>
  );
}

export function ButtonFields({ allowed }: { allowed: ButtonType[] }) {
  const s = useTemplateBuilder();
  // Meta wants quick replies last, so they are shown (and sent) that way.
  const ordered = [
    ...s.buttons.map((button, index) => ({ button, index })).filter((x) => x.button.type !== "QUICK_REPLY"),
    ...s.buttons.map((button, index) => ({ button, index })).filter((x) => x.button.type === "QUICK_REPLY"),
  ];

  return (
    <>
      {ordered.map(({ button, index }) => {
        const copy = button.type === "COPY_CODE";
        const text = copy ? (button.example ?? "") : button.text;
        const limit = copy ? 15 : 25;
        return (
          <div key={index} className="flex flex-wrap items-center gap-2 rounded-[14px] bg-[var(--op-panel)] px-3 py-2.5 shadow-[inset_0_0_0_1px_var(--op-line)]">
            <span className="flex min-w-[110px] flex-none items-center gap-1.5 text-xs font-semibold text-[var(--op-ink-2)]">
              <Icon d={BUTTON_ICONS[button.type]} stroke="#C2410C" />
              {BUTTON_LABELS[button.type]}
            </span>
            <input
              value={text}
              maxLength={limit + 5}
              placeholder={copy ? "Sample code, e.g. SAVE20" : "Button text"}
              aria-label={copy ? "Sample code" : "Button text"}
              onChange={(e) => s.updateButton(index, copy ? { example: e.target.value } : { text: e.target.value })}
              className={`${fieldRow} min-w-0 flex-[1_1_140px]`}
            />
            {button.type === "URL" && (
              <input value={button.url ?? ""} maxLength={2000} placeholder="https://example.com/{{1}}" aria-label="Link" onChange={(e) => s.updateButton(index, { url: e.target.value })} className={`${fieldRow} min-w-0 flex-[1_1_160px] font-mono text-xs`} />
            )}
            {button.type === "URL" && variableTokens(button.url ?? "").length > 0 && (
              <input value={button.example ?? ""} placeholder="Full example link" aria-label="Example link" onChange={(e) => s.updateButton(index, { example: e.target.value })} className={`${fieldRow} min-w-0 basis-full font-mono text-xs`} />
            )}
            {button.type === "PHONE_NUMBER" && (
              <input value={button.phone_number ?? ""} maxLength={20} placeholder="+91 …" aria-label="Phone number" onChange={(e) => s.updateButton(index, { phone_number: e.target.value })} className={`${fieldRow} min-w-0 flex-[1_1_160px] font-mono text-xs`} />
            )}
            {button.type === "FLOW" && (
              <>
                <input value={button.flow_id ?? ""} placeholder="Flow ID" aria-label="Flow ID" onChange={(e) => s.updateButton(index, { flow_id: e.target.value })} className={`${fieldRow} min-w-0 flex-[1_1_120px] font-mono text-xs`} />
                <select
                  aria-label="Flow action"
                  value={button.flow_action ?? "NAVIGATE"}
                  onChange={(e) => s.updateButton(index, { flow_action: e.target.value as "NAVIGATE" | "DATA_EXCHANGE" })}
                  className={`${fieldRow} min-w-0 flex-[1_1_140px]`}
                >
                  <option value="NAVIGATE">Navigate to screen</option>
                  <option value="DATA_EXCHANGE">Data exchange</option>
                </select>
                {(button.flow_action ?? "NAVIGATE") === "NAVIGATE" && (
                  <input value={button.navigate_screen ?? ""} placeholder="First screen ID" aria-label="First screen ID" onChange={(e) => s.updateButton(index, { navigate_screen: e.target.value })} className={`${fieldRow} min-w-0 flex-[1_1_120px] font-mono text-xs`} />
                )}
              </>
            )}
            <span className={`w-[34px] flex-none text-right text-[11px] ${text.length > limit ? "text-[var(--op-bad)]" : "text-[var(--op-muted-2)]"}`}>{text.length}/{limit}</span>
            <RemoveButton label={`Remove button ${text || BUTTON_LABELS[button.type]}`} onClick={() => s.removeButton(index)} />
          </div>
        );
      })}

      <div className="flex flex-wrap gap-1.5">
        {allowed.map((type) => {
          const count = s.buttons.filter((b) => b.type === type).length;
          const full = count >= BUTTON_TYPE_LIMITS[type] || s.buttons.length >= 10;
          return (
            <Chip key={type} role="button" disabled={full} onClick={() => s.addButton(type)}>
              + {BUTTON_LABELS[type]} <span className="font-medium text-[var(--op-muted-2)]">{count}/{BUTTON_TYPE_LIMITS[type]}</span>
            </Chip>
          );
        })}
      </div>

      {s.buttons.length >= 4 && (
        <span className="text-xs text-[var(--op-warn)]">Templates with four or more buttons can&apos;t be opened on WhatsApp desktop. Those recipients are asked to switch to their phone.</span>
      )}
    </>
  );
}

const OTP_CHOICES: { id: OtpType; title: string; sub: string }[] = [
  { id: "COPY_CODE", title: "Copy code", sub: "Works everywhere" },
  { id: "ONE_TAP", title: "One-tap autofill", sub: "Android only" },
  { id: "ZERO_TAP", title: "Zero-tap", sub: "Android only, no tap needed" },
];

function OptionRow({ title, sub, on, onChange }: { title: string; sub: string; on: boolean; onChange: (on: boolean) => void }) {
  return (
    <div className="flex items-center gap-3">
      <span className="flex flex-1 flex-col">
        <span className="text-sm font-semibold">{title}</span>
        <span className={hintCls}>{sub}</span>
      </span>
      <Switch on={on} label={title} onChange={onChange} />
    </div>
  );
}

export function AuthenticationFields() {
  const s = useTemplateBuilder();
  const auth = s.authentication;
  const autofill = auth.otpType !== "COPY_CODE";
  return (
    <>
      <Well className="gap-3">
        <span className="text-[13px] leading-normal text-[var(--op-ink-2)]">Meta writes the text for one-time codes, in every language. You only choose the extras.</span>

        <div role="radiogroup" aria-label="How the code reaches the app" className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          {OTP_CHOICES.map((o) => {
            const on = auth.otpType === o.id;
            return (
              <button
                key={o.id}
                type="button"
                role="radio"
                aria-checked={on}
                onClick={() => s.setAuthentication({ otpType: o.id })}
                className={`flex cursor-pointer flex-col items-start gap-0.5 rounded-xl border-0 px-3 py-2.5 text-left text-[var(--op-ink)] ${on ? "bg-[var(--op-peach-4)] shadow-[inset_0_0_0_1.5px_#E2560F]" : "bg-[var(--op-card)] shadow-[inset_0_0_0_1px_var(--op-line)]"}`}
              >
                <span className="text-[13px] font-semibold">{o.title}</span>
                <span className="text-[11px] text-[var(--op-muted)]">{o.sub}</span>
              </button>
            );
          })}
        </div>
        {auth.otpType === "ZERO_TAP" && (
          <span className="text-xs text-[var(--op-warn)]">Zero-tap&apos;s PendingIntent handshake is deprecated on 15 October 2026. Apps must move to Meta&apos;s OTP Android SDK before then.</span>
        )}

        <OptionRow title="Security reminder" sub="“For your security, do not share this code.”" on={auth.addSecurityRecommendation} onChange={(on) => s.setAuthentication({ addSecurityRecommendation: on })} />
        <OptionRow
          title="Say when the code expires"
          sub={`“This code expires in ${auth.codeExpirationMinutes || 10} minutes.”`}
          on={auth.codeExpirationEnabled}
          onChange={(on) =>
            s.setAuthentication({
              codeExpirationEnabled: on,
              codeExpirationMinutes: on ? auth.codeExpirationMinutes || "10" : auth.codeExpirationMinutes,
            })
          }
        />
        {auth.codeExpirationEnabled && (
          <label className="flex items-center gap-2.5">
            <span className="text-xs font-semibold text-[var(--op-ink-2)]">Minutes</span>
            <input
              value={auth.codeExpirationMinutes}
              inputMode="numeric"
              onChange={(e) => s.setAuthentication({ codeExpirationMinutes: e.target.value.replace(/\D/g, "") })}
              placeholder="1–90"
              aria-label="Code expiry in minutes"
              className={`${fieldSlim} w-24!`}
            />
            <span className={hintCls}>1 to 90</span>
          </label>
        )}
      </Well>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1.5">
          <span className={labelCls}>Button label <span className="font-medium text-[var(--op-muted)]">optional</span></span>
          <input value={auth.buttonText} maxLength={25} onChange={(e) => s.setAuthentication({ buttonText: e.target.value })} placeholder="Copy code" className={field} />
        </label>
        {autofill && (
          <label className="flex flex-col gap-1.5">
            <span className={labelCls}>Autofill label <span className="font-medium text-[var(--op-muted)]">optional</span></span>
            <input value={auth.autofillText} maxLength={25} onChange={(e) => s.setAuthentication({ autofillText: e.target.value })} placeholder="Autofill" className={field} />
          </label>
        )}
      </div>

      {autofill && (
        <Well className="gap-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[13px] font-semibold">Android apps allowed to receive the code</span>
            <button type="button" disabled={auth.supportedApps.length >= 5} onClick={s.addSupportedApp} className={smallChip}>+ Add app</button>
          </div>
          <span className={hintCls}>Up to 5 builds. The signature hash is exactly 11 characters, from Google&apos;s app-signing tooling or Meta&apos;s sms_retriever_hash_v9.sh.</span>
          {auth.supportedApps.map((app, index) => (
            <div key={index} className="flex flex-wrap items-center gap-2">
              <input value={app.package_name} placeholder="com.example.myapp" aria-label="Package name" onChange={(e) => s.updateSupportedApp(index, { package_name: e.target.value })} className={`${fieldRow} min-w-0 flex-[1_1_160px] font-mono text-xs`} />
              <input value={app.signature_hash} maxLength={11} placeholder="11-char hash" aria-label="Signature hash" onChange={(e) => s.updateSupportedApp(index, { signature_hash: e.target.value })} className={`${fieldRow} min-w-0 flex-[1_1_120px] font-mono text-xs`} />
              <RemoveButton label="Remove app" onClick={() => s.removeSupportedApp(index)} />
            </div>
          ))}
        </Well>
      )}

      {auth.otpType === "ZERO_TAP" && (
        <OptionRow
          title="Accept the zero-tap terms"
          sub="The WhatsApp Business Terms apply to delivering codes with no user action. Meta requires this before zero-tap works."
          on={auth.zeroTapTermsAccepted}
          onChange={(on) => s.setAuthentication({ zeroTapTermsAccepted: on })}
        />
      )}
    </>
  );
}

export function OfferFields() {
  const s = useTemplateBuilder();
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor="offer-text" className={labelCls}>Offer label <Required /></label>
      <input id="offer-text" value={s.offerText} maxLength={16} onChange={(e) => s.setOfferText(e.target.value)} placeholder="Expiring offer!" className={field} />
      <span className={`text-right ${hintCls}`}>{s.offerText.length} / 16</span>
      <OptionRow title="Show a live countdown" sub="The expiry time is set when you send. Limited-time offers don't show on WhatsApp web or desktop." on={s.offerHasExpiration} onChange={s.setOfferHasExpiration} />
    </div>
  );
}

export function CarouselFields() {
  const s = useTemplateBuilder();
  const cardFormat = s.cards[0]?.headerFormat ?? "IMAGE";

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className={labelCls}>Cards ({s.cards.length}/10)</span>
        <div className="flex items-center gap-2">
          <select
            aria-label="Card type"
            value={cardFormat}
            onChange={(e) => s.cards.forEach((_, index) => s.updateCard(index, { headerFormat: e.target.value as CardHeaderFormat }))}
            className={`${fieldSlim} w-auto!`}
          >
            <option value="IMAGE">Image cards</option>
            <option value="VIDEO">Video cards</option>
            <option value="PRODUCT">Product cards</option>
          </select>
          <button type="button" disabled={s.cards.length >= 10} onClick={s.addCard} className={smallChip}>+ Add card</button>
        </div>
      </div>
      <span className={hintCls}>Every card must carry the same components: the same media type, all or none with text, and the same buttons in the same order.</span>

      {s.cards.map((card, index) => (
        <Well key={index} className="gap-2.5">
          <div className="flex items-center justify-between">
            <span className="text-[13px] font-semibold">Card {index + 1}</span>
            <button type="button" disabled={s.cards.length <= 2} onClick={() => s.removeCard(index)} className="min-h-7 cursor-pointer border-0 bg-transparent px-1 text-xs font-semibold text-[var(--op-bad)] disabled:cursor-not-allowed disabled:opacity-40">
              Remove
            </button>
          </div>

          {card.headerFormat === "PRODUCT" ? (
            <span className={hintCls}>The image, title and price come from the catalog product you pick when you send.</span>
          ) : (
            <>
              <MediaSample format={card.headerFormat} handle={card.headerExample} onHandle={(handle) => s.updateCard(index, { headerExample: handle })} />
              <textarea
                value={card.bodyText}
                maxLength={160}
                rows={2}
                placeholder="Card text (optional, 160 characters)"
                aria-label={`Card ${index + 1} text`}
                onChange={(e) => s.updateCard(index, { bodyText: e.target.value })}
                className={`${fieldRow} resize-y`}
              />
              {variableTokens(card.bodyText).map((token, tokenIndex) => (
                <label key={token} className="flex items-center gap-2.5">
                  <span className="min-w-[54px] max-w-[40%] flex-none truncate font-mono text-xs font-semibold text-[var(--op-rust)]">{`{{${token}}}`}</span>
                  <input
                    value={card.bodyExamples[tokenIndex] ?? ""}
                    placeholder="Example value"
                    aria-label={`Example for ${token}`}
                    onChange={(e) => {
                      const bodyExamples = [...card.bodyExamples];
                      bodyExamples[tokenIndex] = e.target.value;
                      s.updateCard(index, { bodyExamples });
                    }}
                    className={fieldRow}
                  />
                </label>
              ))}
            </>
          )}

          {card.buttons.map((button, buttonIndex) => (
            <div key={buttonIndex} className="flex flex-wrap items-center gap-2">
              <span className="flex min-w-[110px] flex-none items-center gap-1.5 text-xs font-semibold text-[var(--op-ink-2)]">
                <Icon d={BUTTON_ICONS[button.type]} stroke="#C2410C" />
                {BUTTON_LABELS[button.type]}
              </span>
              <input value={button.text} maxLength={25} placeholder="Button text" aria-label="Button text" onChange={(e) => s.updateCardButton(index, buttonIndex, { text: e.target.value })} className={`${fieldRow} min-w-0 flex-[1_1_120px]`} />
              {button.type === "URL" && (
                <input value={button.url ?? ""} placeholder="https://example.com" aria-label="Link" onChange={(e) => s.updateCardButton(index, buttonIndex, { url: e.target.value })} className={`${fieldRow} min-w-0 flex-[1_1_140px] font-mono text-xs`} />
              )}
              {button.type === "PHONE_NUMBER" && (
                <input value={button.phone_number ?? ""} maxLength={20} placeholder="+91 …" aria-label="Phone number" onChange={(e) => s.updateCardButton(index, buttonIndex, { phone_number: e.target.value })} className={`${fieldRow} min-w-0 flex-[1_1_140px] font-mono text-xs`} />
              )}
              <RemoveButton label="Remove button" onClick={() => s.removeCardButton(index, buttonIndex)} />
            </div>
          ))}

          <div className="flex flex-wrap gap-1.5">
            {(["QUICK_REPLY", "URL", "PHONE_NUMBER"] as ButtonType[]).map((type) => (
              <Chip key={type} role="button" disabled={card.buttons.length >= (card.headerFormat === "PRODUCT" ? 1 : 2)} onClick={() => s.addCardButton(index, type)}>
                + {BUTTON_LABELS[type]}
              </Chip>
            ))}
          </div>
        </Well>
      ))}
    </div>
  );
}
