"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import {
  ArrowLeftIcon,
  BuildingIcon,
  CopyIcon,
  CornerUpLeftIcon,
  ExternalLinkIcon,
  FileIcon,
  ImageIcon,
  LinkIcon,
  MapPinIcon,
  PhoneIcon,
  VideoIcon,
} from "lucide-react";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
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
  HeaderFormat,
  useTemplateBuilder,
} from "@/stores/template-builder";

type Channel = "whatsapp" | "instagram" | "facebook";

const BUTTON_TYPE_LABELS: Record<ButtonType, string> = {
  QUICK_REPLY: "Quick reply",
  URL: "Website link",
  PHONE_NUMBER: "Call phone number",
  COPY_CODE: "Copy offer code",
};

function nextVariable(text: string): string {
  const matches = [...text.matchAll(/\{\{(\d+)\}\}/g)].map((m) => Number(m[1]));
  const next = matches.length ? Math.max(...matches) + 1 : 1;
  return `{{${next}}}`;
}

export default function NewTemplatePage() {
  const router = useRouter();
  const [channel, setChannel] = useState<Channel>("whatsapp");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const {
    name,
    category,
    language,
    headerFormat,
    headerText,
    bodyText,
    footerText,
    buttons,
    setName,
    setCategory,
    setLanguage,
    setHeaderFormat,
    setHeaderText,
    setBodyText,
    setFooterText,
    addButton,
    updateButton,
    removeButton,
    reset,
  } = useTemplateBuilder();

  const missingRequired = !name.trim() || !bodyText.trim();

  async function onSave() {
    setError("");
    setSaving(true);
    try {
      const payload = {
        name: name.trim(),
        category,
        language,
        header:
          headerFormat === "NONE"
            ? null
            : {
                format: headerFormat,
                text: headerFormat === "TEXT" ? headerText : null,
              },
        body: { text: bodyText, examples: [] },
        footer: footerText.trim() ? { text: footerText.trim() } : null,
        buttons,
      };
      const res = await fetch(`${API}/templates`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(formatError(data.detail, "Could not save template"));
        return;
      }
      reset();
      router.push("/dashboard/templates");
    } catch {
      setError("Could not reach the server");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex flex-1 flex-col gap-4 p-4 md:gap-6 md:p-6">
      <Card>
        <CardHeader>
          <CardTitle>New template</CardTitle>
          <CardDescription>
            Pick a channel, then build the template with no code.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-6">
          <div className="flex flex-col gap-2">
            <Label htmlFor="channel">Channel</Label>
            <Select value={channel} onValueChange={(v) => setChannel(v as Channel)}>
              <SelectTrigger id="channel" className="w-full sm:w-64">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="whatsapp">WhatsApp</SelectItem>
                <SelectItem value="facebook" disabled>
                  Facebook — coming soon
                </SelectItem>
                <SelectItem value="instagram" disabled>
                  Instagram — coming soon
                </SelectItem>
              </SelectContent>
            </Select>
          </div>

          {channel !== "whatsapp" && (
            <p className="text-sm text-muted-foreground">
              Template building for this channel isn&apos;t available yet.
            </p>
          )}

          {channel === "whatsapp" && (
            <div className="grid grid-cols-1 gap-8 lg:grid-cols-[1fr_320px]">
              <div className="flex flex-col gap-6">
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div className="flex flex-col gap-2">
                    <Label htmlFor="name">Template name</Label>
                    <Input
                      id="name"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="order_confirmation"
                    />
                    <p className="text-xs text-muted-foreground">
                      Lowercase letters, numbers, and underscores only.
                    </p>
                  </div>
                  <div className="flex flex-col gap-2">
                    <Label htmlFor="category">Category</Label>
                    <Select value={category} onValueChange={(v) => setCategory(v as typeof category)}>
                      <SelectTrigger id="category" className="w-full">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="MARKETING">Marketing</SelectItem>
                        <SelectItem value="UTILITY">Utility</SelectItem>
                        <SelectItem value="AUTHENTICATION">Authentication</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="flex flex-col gap-2">
                    <Label htmlFor="language">Language</Label>
                    <Input
                      id="language"
                      value={language}
                      onChange={(e) => setLanguage(e.target.value)}
                      placeholder="en_US"
                      className="w-full sm:w-40"
                    />
                  </div>
                </div>

                <div className="flex flex-col gap-2">
                  <Label htmlFor="header-format">Header (optional)</Label>
                  <Select
                    value={headerFormat}
                    onValueChange={(v) => setHeaderFormat(v as HeaderFormat)}
                  >
                    <SelectTrigger id="header-format" className="w-full sm:w-64">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="NONE">None</SelectItem>
                      <SelectItem value="TEXT">Text</SelectItem>
                      <SelectItem value="IMAGE">Image</SelectItem>
                      <SelectItem value="VIDEO">Video</SelectItem>
                      <SelectItem value="DOCUMENT">Document</SelectItem>
                      <SelectItem value="LOCATION">Location</SelectItem>
                    </SelectContent>
                  </Select>

                  {headerFormat === "TEXT" && (
                    <div className="flex flex-col gap-1.5">
                      <Input
                        value={headerText}
                        maxLength={60}
                        onChange={(e) => setHeaderText(e.target.value)}
                        placeholder="Your order is on its way"
                      />
                      <div className="flex items-center justify-between">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={headerText.includes("{{1}}")}
                          onClick={() =>
                            setHeaderText(`${headerText}${headerText ? " " : ""}{{1}}`)
                          }
                        >
                          Insert variable
                        </Button>
                        <span className="text-xs text-muted-foreground">
                          {headerText.length}/60
                        </span>
                      </div>
                    </div>
                  )}
                  {(headerFormat === "IMAGE" ||
                    headerFormat === "VIDEO" ||
                    headerFormat === "DOCUMENT") && (
                    <p className="text-xs text-muted-foreground">
                      The {headerFormat.toLowerCase()} asset is uploaded when the
                      template is sent, not at creation time.
                    </p>
                  )}
                  {headerFormat === "LOCATION" && (
                    <p className="text-xs text-muted-foreground">
                      Latitude, longitude, name, and address are provided when the
                      template is sent.
                    </p>
                  )}
                </div>

                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="body">Body</Label>
                  <Textarea
                    id="body"
                    value={bodyText}
                    maxLength={1024}
                    rows={5}
                    onChange={(e) => setBodyText(e.target.value)}
                    placeholder="Hi {{1}}, your order {{2}} has shipped."
                  />
                  <div className="flex items-center justify-between">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => setBodyText(`${bodyText}${bodyText ? " " : ""}${nextVariable(bodyText)}`)}
                    >
                      Insert variable
                    </Button>
                    <span className="text-xs text-muted-foreground">
                      {bodyText.length}/1024
                    </span>
                  </div>
                </div>

                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="footer">Footer (optional)</Label>
                  <Input
                    id="footer"
                    value={footerText}
                    maxLength={60}
                    onChange={(e) => setFooterText(e.target.value)}
                    placeholder="Reply STOP to unsubscribe"
                  />
                </div>

                <div className="flex flex-col gap-3">
                  <Label>Buttons (optional, up to 10)</Label>
                  {buttons.map((button, index) => (
                    <div
                      key={index}
                      className="flex flex-col gap-2 border p-3 sm:flex-row sm:items-start"
                    >
                      <Badge variant="outline" className="mt-1.5 shrink-0">
                        {BUTTON_TYPE_LABELS[button.type]}
                      </Badge>
                      <div className="flex flex-1 flex-col gap-2 sm:flex-row">
                        <Input
                          value={button.text}
                          maxLength={25}
                          placeholder="Button label"
                          onChange={(e) => updateButton(index, { text: e.target.value })}
                        />
                        {button.type === "URL" && (
                          <Input
                            value={button.url ?? ""}
                            maxLength={2000}
                            placeholder="https://example.com/{{1}}"
                            onChange={(e) => updateButton(index, { url: e.target.value })}
                          />
                        )}
                        {button.type === "PHONE_NUMBER" && (
                          <Input
                            value={button.phone_number ?? ""}
                            maxLength={20}
                            placeholder="+1 555 0100"
                            onChange={(e) =>
                              updateButton(index, { phone_number: e.target.value })
                            }
                          />
                        )}
                        {button.type === "COPY_CODE" && (
                          <Input
                            value={button.example ?? ""}
                            maxLength={20}
                            placeholder="Sample code, e.g. SAVE20"
                            onChange={(e) => updateButton(index, { example: e.target.value })}
                          />
                        )}
                      </div>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => removeButton(index)}
                      >
                        Remove
                      </Button>
                    </div>
                  ))}

                  <div className="flex flex-wrap gap-2">
                    {(Object.keys(BUTTON_TYPE_LABELS) as ButtonType[]).map((type) => {
                      const count = buttons.filter((b) => b.type === type).length;
                      const atLimit = count >= BUTTON_TYPE_LIMITS[type] || buttons.length >= 10;
                      return (
                        <Button
                          key={type}
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={atLimit}
                          onClick={() => addButton(type)}
                        >
                          + {BUTTON_TYPE_LABELS[type]}
                        </Button>
                      );
                    })}
                  </div>
                </div>

                {error && <p className="text-sm text-destructive">{error}</p>}

                <div>
                  <Button onClick={onSave} disabled={saving || missingRequired}>
                    {saving ? "Saving…" : "Save template"}
                  </Button>
                </div>
              </div>

              <TemplatePreview
                headerFormat={headerFormat}
                headerText={headerText}
                bodyText={bodyText}
                footerText={footerText}
                buttons={buttons}
              />
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

const BUTTON_ICONS: Record<ButtonType, typeof LinkIcon> = {
  QUICK_REPLY: CornerUpLeftIcon,
  URL: ExternalLinkIcon,
  PHONE_NUMBER: PhoneIcon,
  COPY_CODE: CopyIcon,
};

// WhatsApp shows an image/video/document header as a media block at the top of
// the bubble; text headers render as bold text above the body.
function MediaHeader({ format }: { format: HeaderFormat }) {
  if (format === "IMAGE") {
    return (
      <div className="flex h-32 items-center justify-center rounded-md bg-white/5">
        <ImageIcon className="size-8 text-white/25" />
      </div>
    );
  }
  if (format === "VIDEO") {
    return (
      <div className="flex h-32 items-center justify-center rounded-md bg-white/5">
        <VideoIcon className="size-8 text-white/25" />
      </div>
    );
  }
  if (format === "DOCUMENT") {
    return (
      <div className="flex items-center gap-2 rounded-md bg-white/5 p-2">
        <FileIcon className="size-6 text-white/40" />
        <span className="text-xs text-white/60">document.pdf</span>
      </div>
    );
  }
  return (
    <div className="flex h-28 items-center justify-center rounded-md bg-white/5">
      <MapPinIcon className="size-8 text-white/25" />
    </div>
  );
}

function TemplatePreview({
  headerFormat,
  headerText,
  bodyText,
  footerText,
  buttons,
}: {
  headerFormat: HeaderFormat;
  headerText: string;
  bodyText: string;
  footerText: string;
  buttons: { type: ButtonType; text: string }[];
}) {
  // WhatsApp splits buttons: the first ~2 non-quick-reply "action" buttons show
  // inside the bubble footer; anything beyond spills into a "See all options".
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm font-medium">Preview</p>

      {/* Phone frame — WhatsApp dark mode, to match the dashboard theme. */}
      <div className="mx-auto w-full max-w-[300px] rounded-[2.2rem] border-[6px] border-neutral-800 bg-neutral-800 shadow-xl">
        <div className="overflow-hidden rounded-[1.7rem]">
          {/* WhatsApp chat header */}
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

          {/* Chat wallpaper + incoming message */}
          <div className="min-h-[320px] bg-[#0b141a] p-3">
            <div className="max-w-[92%] rounded-lg rounded-tl-none bg-[#202c33] p-1.5 text-[13px] text-[#e9edef] shadow-sm">
              {headerFormat !== "NONE" && (
                <div className="mb-1">
                  {headerFormat === "TEXT" ? (
                    <p className="px-1 pt-0.5 font-semibold text-[#e9edef]">
                      {headerText || "Header text"}
                    </p>
                  ) : (
                    <MediaHeader format={headerFormat} />
                  )}
                </div>
              )}

              <p className="whitespace-pre-wrap px-1 leading-snug text-[#e9edef]">
                {bodyText || "Body text goes here."}
              </p>

              {footerText && (
                <p className="mt-1 px-1 text-[11px] text-[#8696a0]">{footerText}</p>
              )}

              <div className="flex justify-end px-1 pt-0.5">
                <span className="text-[10px] text-[#8696a0]">12:00 PM</span>
              </div>

              {buttons.length > 0 && (
                <div className="mt-1 border-t border-white/10">
                  {buttons.map((button, index) => {
                    const Icon = BUTTON_ICONS[button.type];
                    return (
                      <div
                        key={index}
                        className="flex items-center justify-center gap-1.5 border-b border-white/5 py-2 text-[13px] font-medium text-[#53bdeb] last:border-b-0"
                      >
                        <Icon className="size-3.5" />
                        {button.text || "Button"}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

