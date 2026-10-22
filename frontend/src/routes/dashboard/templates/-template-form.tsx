import {
  ArrowLeftIcon,
  BuildingIcon,
  ClockIcon,
  CopyIcon,
  CornerUpLeftIcon,
  ExternalLinkIcon,
  FileIcon,
  ImageIcon,
  KeyRoundIcon,
  LayoutGridIcon,
  MapPinIcon,
  PhoneIcon,
  ShoppingBagIcon,
  VideoIcon,
} from "lucide-react";

import { useState } from "react";

import { API } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import {
  BUTTON_TYPE_LIMITS,
  ButtonType,
  CardHeaderFormat,
  HeaderFormat,
  OtpType,
  ParameterFormat,
  TEMPLATE_TYPE_HINTS,
  TEMPLATE_TYPE_LABELS,
  TemplateCategory,
  TemplateType,
  TYPE_RULES,
  nextVariable,
  useTemplateBuilder,
  variableTokens,
} from "@/stores/template-builder";

const SAMPLE_ACCEPT: Record<string, string> = {
  IMAGE: "image/jpeg,image/png",
  VIDEO: "video/mp4,video/3gpp",
  DOCUMENT: "application/pdf",
};

// Upload the sample asset to obtain the handle Meta requires for template review.
function SampleUpload({
  format,
  onHandle,
}: {
  format: string;
  onHandle: (handle: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function upload(file: File) {
    setBusy(true);
    setError(null);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch(`${API}/templates/media`, {
        method: "POST",
        credentials: "include",
        body: form,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detail = data?.detail;
        throw new Error(
          typeof detail === "string"
            ? detail
            : (detail?.message ?? "Upload failed"),
        );
      }
      onHandle(data.handle);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-1">
      <input
        type="file"
        disabled={busy}
        accept={SAMPLE_ACCEPT[format] ?? ""}
        className="text-xs"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) void upload(file);
          e.target.value = "";
        }}
      />
      {busy && <span className="text-xs text-muted-foreground">Uploading…</span>}
      {error && <span className="text-xs text-destructive">{error}</span>}
    </div>
  );
}

const BUTTON_TYPE_LABELS: Record<ButtonType, string> = {
  QUICK_REPLY: "Quick reply",
  URL: "Website link",
  PHONE_NUMBER: "Call phone number",
  COPY_CODE: "Copy offer code",
  FLOW: "WhatsApp Flow",
  VOICE_CALL: "Voice call",
};

const CATEGORY_LABELS: Record<TemplateCategory, string> = {
  MARKETING: "Marketing",
  UTILITY: "Utility",
  AUTHENTICATION: "Authentication",
};

const HEADER_LABELS: Record<HeaderFormat, string> = {
  NONE: "None",
  TEXT: "Text",
  IMAGE: "Image",
  VIDEO: "Video",
  DOCUMENT: "Document",
  LOCATION: "Location",
};

const OTP_LABELS: Record<OtpType, string> = {
  COPY_CODE: "Copy code — works everywhere",
  ONE_TAP: "One-tap autofill — Android only",
  ZERO_TAP: "Zero-tap — Android only, no user action",
};

// Meta labels these itself; the business never gets to change the wording.
const FIXED_BUTTON_TEXT: Partial<Record<TemplateType, string>> = {
  CATALOG: "View catalog",
  MPM: "View items",
  SPM: "View",
};

const TEMPLATE_TYPES = Object.keys(TEMPLATE_TYPE_LABELS) as TemplateType[];

export interface TemplateFormProps {
  submitLabel: string;
  saving: boolean;
  error: string;
  /** Name and language are immutable once a template exists on Meta. */
  lockIdentity?: boolean;
  notice?: string;
  /** Extra fields shown first in the Basics card (the channel picker on New template). */
  leading?: React.ReactNode;
  onSubmit: () => void;
}

// One titled white card per part of the template, like the other dashboard pages.
function Section({ title, sub, children }: { title: string; sub: string; children: React.ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col gap-5 rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] p-5 sm:p-6">
      <div className="border-b border-[var(--op-line-2)] pb-4">
        <h2 className="m-0 text-[17px] font-semibold tracking-[-0.01em]">{title}</h2>
        <p className="m-0 mt-1 text-[13px] text-[var(--op-muted)]">{sub}</p>
      </div>
      {children}
    </section>
  );
}

export function TemplateForm({
  submitLabel,
  saving,
  error,
  lockIdentity = false,
  notice,
  leading,
  onSubmit,
}: TemplateFormProps) {
  const s = useTemplateBuilder();
  const rules = TYPE_RULES[s.templateType];

  const isAuth = s.templateType === "AUTHENTICATION";
  const bodyTokens = variableTokens(s.bodyText);
  const missingRequired =
    !s.name.trim() ||
    (!isAuth && !s.bodyText.trim()) ||
    (rules.headerRequired && !s.headerText.trim()) ||
    (s.templateType === "LIMITED_TIME_OFFER" && !s.offerText.trim());

  return (
    <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[1fr_340px]">
      <div className="flex min-w-0 flex-col gap-4">
        <Section title="Basics" sub="What kind of template this is, and how Meta files it.">
        {leading}
        <div className="flex flex-col gap-2">
          <Label htmlFor="template-type">Template type</Label>
          <Select
            value={s.templateType}
            onValueChange={(v) => s.setTemplateType(v as TemplateType)}
          >
            <SelectTrigger id="template-type" className="w-full sm:w-80">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {TEMPLATE_TYPES.map((type) => (
                <SelectItem key={type} value={type}>
                  {TEMPLATE_TYPE_LABELS[type]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <p className="text-xs text-muted-foreground">
            {TEMPLATE_TYPE_HINTS[s.templateType]}
          </p>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="flex flex-col gap-2">
            <Label htmlFor="name">Template name</Label>
            <Input
              id="name"
              value={s.name}
              disabled={lockIdentity}
              onChange={(e) => s.setName(e.target.value)}
              placeholder="order_confirmation"
            />
            <p className="text-xs text-muted-foreground">
              {lockIdentity
                ? "Fixed once the template exists — save it under a new name to change it."
                : "Lowercase letters, numbers, and underscores only."}
            </p>
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="category">Category</Label>
            <Select
              value={s.category}
              onValueChange={(v) => s.setCategory(v as TemplateCategory)}
            >
              <SelectTrigger id="category" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {rules.categories.map((category) => (
                  <SelectItem key={category} value={category}>
                    {CATEGORY_LABELS[category]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">
              Meta can recategorize a template after approval; the list follows it.
            </p>
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="language">Language</Label>
            <Input
              id="language"
              value={s.language}
              disabled={lockIdentity}
              onChange={(e) => s.setLanguage(e.target.value)}
              placeholder="en_US"
              className="w-full sm:w-40"
            />
          </div>
          {!isAuth && (
            <div className="flex flex-col gap-2">
              <Label htmlFor="parameter-format">Variable style</Label>
              <Select
                value={s.parameterFormat}
                onValueChange={(v) => s.setParameterFormat(v as ParameterFormat)}
              >
                <SelectTrigger id="parameter-format" className="w-full sm:w-56">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="POSITIONAL">Numbered — {"{{1}}"}</SelectItem>
                  <SelectItem value="NAMED">Named — {"{{first_name}}"}</SelectItem>
                </SelectContent>
              </Select>
              <p className="text-xs text-muted-foreground">
                One style per template — Meta rejects a mix of the two.
              </p>
            </div>
          )}
          {s.category === "UTILITY" && (
            <div className="flex flex-col gap-2">
              <Label htmlFor="sub-category">Sub-category (optional)</Label>
              <Select
                value={s.subCategory || "NONE"}
                onValueChange={(v) => s.setSubCategory(v === "NONE" ? "" : v)}
              >
                <SelectTrigger id="sub-category" className="w-full sm:w-56">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="NONE">None</SelectItem>
                  <SelectItem value="ORDER_DETAILS">Order details</SelectItem>
                  <SelectItem value="ORDER_STATUS">Order status</SelectItem>
                </SelectContent>
              </Select>
            </div>
          )}
          <div className="flex flex-col gap-2">
            <Label htmlFor="ttl">Send time-to-live (optional)</Label>
            <Input
              id="ttl"
              value={s.ttlSeconds}
              inputMode="numeric"
              onChange={(e) => s.setTtlSeconds(e.target.value.replace(/\D/g, ""))}
              placeholder="Seconds, e.g. 600"
              className="w-full sm:w-56"
            />
            <p className="text-xs text-muted-foreground">
              How long Meta keeps retrying delivery before giving up.
            </p>
          </div>
        </div>
        </Section>

        {isAuth ? (
          <Section title="Code message" sub="Meta writes the text; you choose the extras and the copy button.">
            <AuthenticationFields />
          </Section>
        ) : (
          <>
            <Section title="Message" sub="Header, body and footer. Every variable needs an example for Meta's review.">
            {rules.headers.length > 0 && <HeaderFields />}
            <BodyFields tokens={bodyTokens} />
            {rules.footer && (
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="footer">Footer (optional)</Label>
                <Input
                  id="footer"
                  value={s.footerText}
                  maxLength={60}
                  onChange={(e) => s.setFooterText(e.target.value)}
                  placeholder="Reply STOP to unsubscribe"
                />
              </div>
            )}
            {s.templateType === "LIMITED_TIME_OFFER" && <OfferFields />}
            {s.templateType === "CAROUSEL" && <CarouselFields />}
            </Section>
            {(rules.buttons.length > 0 || FIXED_BUTTON_TEXT[s.templateType]) && (
              <Section title="Buttons" sub="Optional actions shown under the message, up to 10.">
                {rules.buttons.length > 0 && <ButtonFields allowed={rules.buttons} />}
                {FIXED_BUTTON_TEXT[s.templateType] && (
                  <p className="m-0 text-sm text-muted-foreground">
                    Meta adds a fixed “{FIXED_BUTTON_TEXT[s.templateType]}” button to
                    this template. The products themselves are chosen when you send it.
                  </p>
                )}
              </Section>
            )}
          </>
        )}
      </div>

      {/* Preview and the save button stay in view while the form scrolls. */}
      <aside className="flex flex-col gap-4 lg:sticky lg:top-4">
        <div className="rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] p-5">
          <TemplatePreview />
        </div>
        <div className="flex flex-col gap-3 rounded-[22px] border border-[var(--op-line)] bg-[var(--op-card)] p-5">
          {notice && <p className="m-0 text-[13px] leading-relaxed text-[var(--op-muted)]">{notice}</p>}
          {error && <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-[13px] text-[var(--op-bad)]">{error}</p>}
          {missingRequired && !saving && (
            <p className="m-0 text-[13px] text-[var(--op-warn)]">Fill in the name{isAuth ? "" : " and body"} to continue.</p>
          )}
          <button
            type="button"
            onClick={onSubmit}
            disabled={saving || missingRequired}
            className="flex min-h-12 w-full cursor-pointer items-center justify-center rounded-full border-0 bg-[#C2410C] px-6 text-[15px] font-semibold text-white disabled:cursor-default disabled:opacity-50"
          >
            {saving ? "Saving…" : submitLabel}
          </button>
        </div>
      </aside>
    </div>
  );
}

function HeaderFields() {
  const s = useTemplateBuilder();
  const rules = TYPE_RULES[s.templateType];
  const isMedia = ["IMAGE", "VIDEO", "DOCUMENT"].includes(s.headerFormat);

  return (
    <div className="flex flex-col gap-2">
      <Label htmlFor="header-format">
        Header{rules.headerRequired ? "" : " (optional)"}
      </Label>
      <Select
        value={s.headerFormat}
        onValueChange={(v) => s.setHeaderFormat(v as HeaderFormat)}
      >
        <SelectTrigger id="header-format" className="w-full sm:w-64">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {rules.headers.map((format) => (
            <SelectItem key={format} value={format}>
              {HEADER_LABELS[format]}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>

      {s.headerFormat === "TEXT" && (
        <div className="flex flex-col gap-1.5">
          <Input
            value={s.headerText}
            maxLength={60}
            onChange={(e) => s.setHeaderText(e.target.value)}
            placeholder="Your order is on its way"
          />
          <div className="flex items-center justify-between">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={variableTokens(s.headerText).length >= 1}
              onClick={() =>
                s.setHeaderText(
                  `${s.headerText}${s.headerText ? " " : ""}${nextVariable(
                    s.headerText,
                    s.parameterFormat,
                  )}`,
                )
              }
            >
              Insert variable
            </Button>
            <span className="text-xs text-muted-foreground">
              {s.headerText.length}/60
            </span>
          </div>
          {variableTokens(s.headerText).length > 0 && (
            <Input
              value={s.headerExample}
              onChange={(e) => s.setHeaderExample(e.target.value)}
              placeholder="Example value for the header variable"
            />
          )}
        </div>
      )}

      {isMedia && (
        <div className="flex flex-col gap-1.5">
          <Input
            value={s.headerExample}
            onChange={(e) => s.setHeaderExample(e.target.value)}
            placeholder="Sample media handle, e.g. 4:aW1hZ2U..."
          />
          <SampleUpload
            format={s.headerFormat}
            onHandle={(handle) => s.setHeaderExample(handle)}
          />
          <p className="text-xs text-muted-foreground">
            Meta reviews a sample asset. Upload it with the Resumable Upload API
            and paste the handle it returns — the real{" "}
            {s.headerFormat.toLowerCase()} is attached when you send.
          </p>
        </div>
      )}

      {s.headerFormat === "LOCATION" && (
        <p className="text-xs text-muted-foreground">
          Latitude, longitude, name, and address are provided when the template
          is sent.
        </p>
      )}
    </div>
  );
}

function BodyFields({ tokens }: { tokens: string[] }) {
  const s = useTemplateBuilder();
  const max = TYPE_RULES[s.templateType].bodyMax;

  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor="body">Body</Label>
      <Textarea
        id="body"
        value={s.bodyText}
        maxLength={max}
        rows={5}
        onChange={(e) => s.setBodyText(e.target.value)}
        placeholder={
          s.parameterFormat === "NAMED"
            ? "Hi {{first_name}}, your order {{order_id}} has shipped."
            : "Hi {{1}}, your order {{2}} has shipped."
        }
      />
      <div className="flex items-center justify-between">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            s.setBodyText(
              `${s.bodyText}${s.bodyText ? " " : ""}${nextVariable(
                s.bodyText,
                s.parameterFormat,
              )}`,
            )
          }
        >
          Insert variable
        </Button>
        <span className="text-xs text-muted-foreground">
          {s.bodyText.length}/{max}
        </span>
      </div>

      {tokens.length > 0 && (
        <div className="mt-2 flex flex-col gap-2 border p-3">
          <p className="text-xs text-muted-foreground">
            Meta reviews the template with real-looking values. Every variable
            needs one.
          </p>
          {tokens.map((token, index) => (
            <div key={token} className="flex items-center gap-2">
              <Badge variant="outline" className="shrink-0 font-mono">
                {`{{${token}}}`}
              </Badge>
              <Input
                value={s.bodyExamples[index] ?? ""}
                onChange={(e) => s.setBodyExample(index, e.target.value)}
                placeholder="Example value"
              />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function ButtonFields({ allowed }: { allowed: ButtonType[] }) {
  const s = useTemplateBuilder();

  return (
    <div className="flex flex-col gap-3">
      {s.buttons.map((button, index) => (
        <div
          key={index}
          className="flex flex-col gap-2 border p-3 sm:flex-row sm:items-start"
        >
          <Badge variant="outline" className="mt-1.5 shrink-0">
            {BUTTON_TYPE_LABELS[button.type]}
          </Badge>
          <div className="flex flex-1 flex-col gap-2 sm:flex-row">
            {button.type !== "COPY_CODE" && (
              <Input
                value={button.text}
                maxLength={25}
                placeholder="Button label"
                onChange={(e) => s.updateButton(index, { text: e.target.value })}
              />
            )}
            {button.type === "URL" && (
              <Input
                value={button.url ?? ""}
                maxLength={2000}
                placeholder="https://example.com/{{1}}"
                onChange={(e) => s.updateButton(index, { url: e.target.value })}
              />
            )}
            {button.type === "URL" && variableTokens(button.url ?? "").length > 0 && (
              <Input
                value={button.example ?? ""}
                placeholder="Full example URL"
                onChange={(e) => s.updateButton(index, { example: e.target.value })}
              />
            )}
            {button.type === "PHONE_NUMBER" && (
              <Input
                value={button.phone_number ?? ""}
                maxLength={20}
                placeholder="+1 555 0100"
                onChange={(e) =>
                  s.updateButton(index, { phone_number: e.target.value })
                }
              />
            )}
            {button.type === "FLOW" && (
              <>
                <Input
                  value={button.flow_id ?? ""}
                  placeholder="Flow ID"
                  onChange={(e) => s.updateButton(index, { flow_id: e.target.value })}
                />
                <select
                  className="h-9 rounded-md border bg-transparent px-2 text-sm"
                  value={button.flow_action ?? "NAVIGATE"}
                  onChange={(e) =>
                    s.updateButton(index, {
                      flow_action: e.target.value as "NAVIGATE" | "DATA_EXCHANGE",
                    })
                  }
                >
                  <option value="NAVIGATE">Navigate to screen</option>
                  <option value="DATA_EXCHANGE">Data exchange</option>
                </select>
                {(button.flow_action ?? "NAVIGATE") === "NAVIGATE" && (
                  <Input
                    value={button.navigate_screen ?? ""}
                    placeholder="First screen ID"
                    onChange={(e) =>
                      s.updateButton(index, { navigate_screen: e.target.value })
                    }
                  />
                )}
              </>
            )}
            {button.type === "COPY_CODE" && (
              <Input
                value={button.example ?? ""}
                maxLength={15}
                placeholder="Sample code, e.g. SAVE20"
                onChange={(e) => s.updateButton(index, { example: e.target.value })}
              />
            )}
          </div>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => s.removeButton(index)}
          >
            Remove
          </Button>
        </div>
      ))}

      <div className="flex flex-wrap gap-2">
        {allowed.map((type) => {
          const count = s.buttons.filter((b) => b.type === type).length;
          const atLimit = count >= BUTTON_TYPE_LIMITS[type] || s.buttons.length >= 10;
          return (
            <Button
              key={type}
              type="button"
              variant="outline"
              size="sm"
              disabled={atLimit}
              onClick={() => s.addButton(type)}
            >
              + {BUTTON_TYPE_LABELS[type]}
            </Button>
          );
        })}
      </div>

      {s.buttons.length >= 4 && (
        <p className="text-xs text-amber-600">
          Templates with four or more buttons cannot be opened on WhatsApp
          desktop — those recipients are asked to switch to their phone.
        </p>
      )}
    </div>
  );
}

function AuthenticationFields() {
  const s = useTemplateBuilder();
  const auth = s.authentication;
  const autofill = auth.otpType !== "COPY_CODE";

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted-foreground">
        Meta writes the message for authentication templates. You choose how the
        code reaches the app and which two optional lines are added.
      </p>

      <div className="flex flex-col gap-2">
        <Label htmlFor="otp-type">Code delivery</Label>
        <Select
          value={auth.otpType}
          onValueChange={(v) => s.setAuthentication({ otpType: v as OtpType })}
        >
          <SelectTrigger id="otp-type" className="w-full sm:w-80">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {(Object.keys(OTP_LABELS) as OtpType[]).map((type) => (
              <SelectItem key={type} value={type}>
                {OTP_LABELS[type]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {auth.otpType === "ZERO_TAP" && (
          <p className="text-xs text-amber-600">
            Zero-tap&apos;s PendingIntent handshake is deprecated on 15 October
            2026 — apps must move to Meta&apos;s OTP Android SDK before then.
          </p>
        )}
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="flex flex-col gap-2">
          <Label htmlFor="otp-button-text">Button label (optional)</Label>
          <Input
            id="otp-button-text"
            value={auth.buttonText}
            maxLength={25}
            onChange={(e) => s.setAuthentication({ buttonText: e.target.value })}
            placeholder="Copy code"
          />
        </div>
        {autofill && (
          <div className="flex flex-col gap-2">
            <Label htmlFor="otp-autofill-text">Autofill label (optional)</Label>
            <Input
              id="otp-autofill-text"
              value={auth.autofillText}
              maxLength={25}
              onChange={(e) => s.setAuthentication({ autofillText: e.target.value })}
              placeholder="Autofill"
            />
          </div>
        )}
        <div className="flex flex-col gap-2">
          <Label htmlFor="otp-expiry">Code expiry (optional)</Label>
          <Input
            id="otp-expiry"
            value={auth.codeExpirationMinutes}
            inputMode="numeric"
            onChange={(e) =>
              s.setAuthentication({
                codeExpirationMinutes: e.target.value.replace(/\D/g, ""),
              })
            }
            placeholder="1–90 minutes"
          />
          <p className="text-xs text-muted-foreground">
            Adds “This code expires in N minutes.” as the footer.
          </p>
        </div>
      </div>

      <label className="flex items-start gap-2 text-sm">
        <Checkbox
          checked={auth.addSecurityRecommendation}
          onCheckedChange={(checked) =>
            s.setAuthentication({ addSecurityRecommendation: checked === true })
          }
        />
        <span>
          Add Meta&apos;s security line — “For your security, do not share this
          code.”
        </span>
      </label>

      {autofill && (
        <div className="flex flex-col gap-3 border p-3">
          <div className="flex items-center justify-between">
            <Label>Android apps allowed to receive the code</Label>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={auth.supportedApps.length >= 5}
              onClick={s.addSupportedApp}
            >
              + Add app
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">
            Up to 5 builds. The signature hash is exactly 11 characters, from
            Google&apos;s app-signing tooling or Meta&apos;s
            sms_retriever_hash_v9.sh.
          </p>
          {auth.supportedApps.length === 0 && (
            <p className="text-xs text-destructive">
              {auth.otpType} needs at least one registered app.
            </p>
          )}
          {auth.supportedApps.map((app, index) => (
            <div key={index} className="flex flex-col gap-2 sm:flex-row">
              <Input
                value={app.package_name}
                placeholder="com.example.myapp"
                onChange={(e) =>
                  s.updateSupportedApp(index, { package_name: e.target.value })
                }
              />
              <Input
                value={app.signature_hash}
                maxLength={11}
                placeholder="11-char hash"
                onChange={(e) =>
                  s.updateSupportedApp(index, { signature_hash: e.target.value })
                }
              />
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => s.removeSupportedApp(index)}
              >
                Remove
              </Button>
            </div>
          ))}
        </div>
      )}

      {auth.otpType === "ZERO_TAP" && (
        <label className="flex items-start gap-2 text-sm">
          <Checkbox
            checked={auth.zeroTapTermsAccepted}
            onCheckedChange={(checked) =>
              s.setAuthentication({ zeroTapTermsAccepted: checked === true })
            }
          />
          <span>
            I accept that the WhatsApp Business Terms apply to delivering codes
            with no user action. Meta requires this before zero-tap works.
          </span>
        </label>
      )}
    </div>
  );
}

function OfferFields() {
  const s = useTemplateBuilder();
  return (
    <div className="flex flex-col gap-2">
      <Label htmlFor="offer-text">Offer label</Label>
      <Input
        id="offer-text"
        value={s.offerText}
        maxLength={16}
        onChange={(e) => s.setOfferText(e.target.value)}
        placeholder="Expiring offer!"
      />
      <div className="flex items-center justify-between">
        <label className="flex items-center gap-2 text-sm">
          <Checkbox
            checked={s.offerHasExpiration}
            onCheckedChange={(checked) => s.setOfferHasExpiration(checked === true)}
          />
          <span>Show a live countdown</span>
        </label>
        <span className="text-xs text-muted-foreground">{s.offerText.length}/16</span>
      </div>
      <p className="text-xs text-muted-foreground">
        The expiry timestamp is supplied when you send. Limited-time offers do
        not render on WhatsApp web or desktop.
      </p>
    </div>
  );
}

function CarouselFields() {
  const s = useTemplateBuilder();
  const cardFormat = s.cards[0]?.headerFormat ?? "IMAGE";

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Label>Cards ({s.cards.length}/10)</Label>
        <div className="flex items-center gap-2">
          <Select
            value={cardFormat}
            onValueChange={(v) =>
              s.cards.forEach((_, index) =>
                s.updateCard(index, { headerFormat: v as CardHeaderFormat }),
              )
            }
          >
            <SelectTrigger className="w-44">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="IMAGE">Image cards</SelectItem>
              <SelectItem value="VIDEO">Video cards</SelectItem>
              <SelectItem value="PRODUCT">Product cards</SelectItem>
            </SelectContent>
          </Select>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={s.cards.length >= 10}
            onClick={s.addCard}
          >
            + Add card
          </Button>
        </div>
      </div>
      <p className="text-xs text-muted-foreground">
        Every card must carry the same components — same media type, all or none
        with body text, and the same buttons in the same order.
      </p>

      {s.cards.map((card, index) => (
        <div key={index} className="flex flex-col gap-2 border p-3">
          <div className="flex items-center justify-between">
            <Badge variant="outline">Card {index + 1}</Badge>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={s.cards.length <= 2}
              onClick={() => s.removeCard(index)}
            >
              Remove
            </Button>
          </div>

          {card.headerFormat === "PRODUCT" ? (
            <p className="text-xs text-muted-foreground">
              The image, title, and price come from the catalog product you pick
              when you send.
            </p>
          ) : (
            <>
              <Input
                value={card.headerExample}
                placeholder={`Sample ${card.headerFormat.toLowerCase()} handle`}
                onChange={(e) => s.updateCard(index, { headerExample: e.target.value })}
              />
              <SampleUpload
                format={card.headerFormat}
                onHandle={(handle) => s.updateCard(index, { headerExample: handle })}
              />
              <Textarea
                value={card.bodyText}
                maxLength={160}
                rows={2}
                placeholder="Card text (optional, 160 characters)"
                onChange={(e) => s.updateCard(index, { bodyText: e.target.value })}
              />
              {variableTokens(card.bodyText).map((token, tokenIndex) => (
                <div key={token} className="flex items-center gap-2">
                  <Badge variant="outline" className="shrink-0 font-mono">
                    {`{{${token}}}`}
                  </Badge>
                  <Input
                    value={card.bodyExamples[tokenIndex] ?? ""}
                    placeholder="Example value"
                    onChange={(e) => {
                      const bodyExamples = [...card.bodyExamples];
                      bodyExamples[tokenIndex] = e.target.value;
                      s.updateCard(index, { bodyExamples });
                    }}
                  />
                </div>
              ))}
            </>
          )}

          {card.buttons.map((button, buttonIndex) => (
            <div key={buttonIndex} className="flex flex-col gap-2 sm:flex-row">
              <Badge variant="outline" className="mt-1.5 shrink-0">
                {BUTTON_TYPE_LABELS[button.type]}
              </Badge>
              <Input
                value={button.text}
                maxLength={25}
                placeholder="Button label"
                onChange={(e) =>
                  s.updateCardButton(index, buttonIndex, { text: e.target.value })
                }
              />
              {button.type === "URL" && (
                <Input
                  value={button.url ?? ""}
                  placeholder="https://example.com"
                  onChange={(e) =>
                    s.updateCardButton(index, buttonIndex, { url: e.target.value })
                  }
                />
              )}
              {button.type === "PHONE_NUMBER" && (
                <Input
                  value={button.phone_number ?? ""}
                  maxLength={20}
                  placeholder="+1 555 0100"
                  onChange={(e) =>
                    s.updateCardButton(index, buttonIndex, {
                      phone_number: e.target.value,
                    })
                  }
                />
              )}
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => s.removeCardButton(index, buttonIndex)}
              >
                Remove
              </Button>
            </div>
          ))}

          <div className="flex flex-wrap gap-2">
            {(["QUICK_REPLY", "URL", "PHONE_NUMBER"] as ButtonType[]).map((type) => (
              <Button
                key={type}
                type="button"
                variant="outline"
                size="sm"
                disabled={
                  card.buttons.length >= (card.headerFormat === "PRODUCT" ? 1 : 2)
                }
                onClick={() => s.addCardButton(index, type)}
              >
                + {BUTTON_TYPE_LABELS[type]}
              </Button>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

const BUTTON_ICONS: Record<ButtonType, typeof CopyIcon> = {
  QUICK_REPLY: CornerUpLeftIcon,
  URL: ExternalLinkIcon,
  PHONE_NUMBER: PhoneIcon,
  COPY_CODE: CopyIcon,
  FLOW: ExternalLinkIcon,
  VOICE_CALL: PhoneIcon,
};

const MEDIA_ICONS: Record<string, typeof ImageIcon> = {
  IMAGE: ImageIcon,
  VIDEO: VideoIcon,
  DOCUMENT: FileIcon,
  LOCATION: MapPinIcon,
  PRODUCT: ShoppingBagIcon,
};

function MediaHeader({ format, height = "h-32" }: { format: string; height?: string }) {
  const Icon = MEDIA_ICONS[format] ?? ImageIcon;
  if (format === "DOCUMENT") {
    return (
      <div className="flex items-center gap-2 rounded-md bg-white/5 p-2">
        <Icon className="size-6 text-white/40" />
        <span className="text-xs text-white/60">document.pdf</span>
      </div>
    );
  }
  return (
    <div
      className={`flex ${height} items-center justify-center rounded-md bg-white/5`}
    >
      <Icon className="size-8 text-white/25" />
    </div>
  );
}

function PreviewButtons({
  buttons,
  fixed,
}: {
  buttons: { type: ButtonType; text: string }[];
  fixed?: string;
}) {
  if (!buttons.length && !fixed) return null;
  return (
    <div className="mt-1 border-t border-white/10">
      {buttons.map((button, index) => {
        const Icon = BUTTON_ICONS[button.type];
        return (
          <div
            key={index}
            className="flex items-center justify-center gap-1.5 border-b border-white/5 py-2 text-[13px] font-medium text-[#53bdeb] last:border-b-0"
          >
            <Icon className="size-3.5" />
            {button.text || (button.type === "COPY_CODE" ? "Copy code" : "Button")}
          </div>
        );
      })}
      {fixed && (
        <div className="flex items-center justify-center gap-1.5 py-2 text-[13px] font-medium text-[#53bdeb]">
          <ShoppingBagIcon className="size-3.5" />
          {fixed}
        </div>
      )}
    </div>
  );
}

function TemplatePreview() {
  const s = useTemplateBuilder();
  const type = s.templateType;
  const rules = TYPE_RULES[type];
  const auth = s.authentication;

  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm font-medium">Preview</p>

      <div className="mx-auto w-full max-w-[300px] rounded-[2.2rem] border-[6px] border-neutral-800 bg-neutral-800 shadow-xl">
        <div className="overflow-hidden rounded-[1.7rem]">
          <div className="flex items-center gap-2 bg-[#202c33] px-3 py-2.5 text-[#e9edef]">
            <ArrowLeftIcon className="size-4 shrink-0" />
            <div className="flex size-8 shrink-0 items-center justify-center rounded-full bg-[#6a7175] text-xs font-semibold text-white">
              <BuildingIcon className="size-4" />
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-semibold leading-tight">
                Your business
              </p>
              <p className="truncate text-[10px] leading-tight text-[#8696a0]">
                online
              </p>
            </div>
            <VideoIcon className="size-4 shrink-0" />
            <PhoneIcon className="size-4 shrink-0" />
          </div>

          <div className="min-h-[320px] bg-[#0b141a] p-3">
            <div className="max-w-[92%] rounded-lg rounded-tl-none bg-[#202c33] p-1.5 text-[13px] text-[#e9edef] shadow-sm">
              {type === "AUTHENTICATION" ? (
                <>
                  <p className="flex items-center gap-1.5 px-1 leading-snug">
                    <KeyRoundIcon className="size-3.5 text-[#8696a0]" />
                    <span>
                      <span className="font-semibold">123456</span> is your
                      verification code.
                    </span>
                  </p>
                  {auth.addSecurityRecommendation && (
                    <p className="px-1 pt-1 leading-snug">
                      For your security, do not share this code.
                    </p>
                  )}
                  {auth.codeExpirationMinutes && (
                    <p className="mt-1 px-1 text-[11px] text-[#8696a0]">
                      This code expires in {auth.codeExpirationMinutes} minutes.
                    </p>
                  )}
                  <div className="flex justify-end px-1 pt-0.5">
                    <span className="text-[10px] text-[#8696a0]">12:00 PM</span>
                  </div>
                  <div className="mt-1 border-t border-white/10">
                    <div className="flex items-center justify-center gap-1.5 py-2 text-[13px] font-medium text-[#53bdeb]">
                      <CopyIcon className="size-3.5" />
                      {auth.otpType === "COPY_CODE"
                        ? auth.buttonText || "Copy code"
                        : auth.autofillText || auth.buttonText || "Autofill"}
                    </div>
                  </div>
                </>
              ) : (
                <>
                  {type === "LIMITED_TIME_OFFER" && (
                    <div className="mb-1 flex items-center gap-1.5 rounded-md bg-white/5 px-2 py-1.5 text-[11px] text-[#e9edef]">
                      <ClockIcon className="size-3.5 text-[#53bdeb]" />
                      <span>{s.offerText || "Expiring offer!"}</span>
                      {s.offerHasExpiration && (
                        <span className="ml-auto text-[#8696a0]">02:14:59</span>
                      )}
                    </div>
                  )}

                  {s.headerFormat !== "NONE" && rules.headers.includes(s.headerFormat) && (
                    <div className="mb-1">
                      {s.headerFormat === "TEXT" ? (
                        <p className="px-1 pt-0.5 font-semibold text-[#e9edef]">
                          {s.headerText || "Header text"}
                        </p>
                      ) : (
                        <MediaHeader format={s.headerFormat} />
                      )}
                    </div>
                  )}

                  {type === "SPM" && (
                    <div className="mb-1">
                      <MediaHeader format="PRODUCT" height="h-24" />
                    </div>
                  )}

                  <p className="whitespace-pre-wrap px-1 leading-snug text-[#e9edef]">
                    {s.bodyText || "Body text goes here."}
                  </p>

                  {rules.footer && s.footerText && (
                    <p className="mt-1 px-1 text-[11px] text-[#8696a0]">
                      {s.footerText}
                    </p>
                  )}

                  <div className="flex justify-end px-1 pt-0.5">
                    <span className="text-[10px] text-[#8696a0]">12:00 PM</span>
                  </div>

                  <PreviewButtons
                    buttons={rules.buttons.length ? s.buttons : []}
                    fixed={FIXED_BUTTON_TEXT[type]}
                  />
                </>
              )}
            </div>

            {type === "CAROUSEL" && (
              <div className="mt-2 flex gap-2 overflow-x-auto pb-1">
                {s.cards.map((card, index) => (
                  <div
                    key={index}
                    className="w-[150px] shrink-0 rounded-lg bg-[#202c33] p-1.5 text-[12px] text-[#e9edef]"
                  >
                    <MediaHeader format={card.headerFormat} height="h-20" />
                    {card.headerFormat === "PRODUCT" ? (
                      <p className="px-1 pt-1 leading-snug text-[#8696a0]">
                        Product name · price
                      </p>
                    ) : (
                      <p className="px-1 pt-1 leading-snug">
                        {card.bodyText || `Card ${index + 1}`}
                      </p>
                    )}
                    <PreviewButtons buttons={card.buttons} />
                  </div>
                ))}
              </div>
            )}

            {type === "CATALOG" || type === "MPM" ? (
              <p className="mt-2 flex items-center gap-1.5 text-[10px] text-[#8696a0]">
                <LayoutGridIcon className="size-3" />
                Products are chosen at send time.
              </p>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}
