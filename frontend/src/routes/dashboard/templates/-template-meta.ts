// How the templates list talks about a template: plain-language status, what went wrong, and when.
import type { TemplateComponents } from "@/lib/template-preview";
import type { TemplateCategory } from "@/stores/template-builder";

export type Template = {
  id: string;
  channel: string;
  name: string;
  category: TemplateCategory;
  language: string;
  status: string;
  rejected_reason: string | null;
  quality_score: string | null;
  meta_template_id: string | null;
  components: TemplateComponents | null;
  created_at: string;
  updated_at: string;
  status_updated_at: string | null;
};

// Only these Meta states permit edits.
export const EDITABLE = new Set(["APPROVED", "REJECTED", "PAUSED", "DRAFT"]);

const OK = "bg-[var(--op-ok-bg)] text-[var(--op-ok)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]";
const WARN = "bg-[var(--op-warn-bg)] text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]";
const BAD = "bg-[var(--op-bad-bg)] text-[var(--op-bad)] shadow-[inset_0_0_0_1px_var(--op-bad-line)]";
const NEUTRAL = "bg-[var(--op-chip)] text-[var(--op-ink-3)] shadow-[inset_0_0_0_1px_var(--op-line-4)]";

export const STATUS_LOOK: Record<string, { label: string; tone: string }> = {
  APPROVED: { label: "Approved", tone: OK },
  PENDING: { label: "In review", tone: WARN },
  IN_APPEAL: { label: "In appeal", tone: WARN },
  REJECTED: { label: "Rejected", tone: BAD },
  PAUSED: { label: "Paused by Meta", tone: BAD },
  DISABLED: { label: "Disabled", tone: NEUTRAL },
  DRAFT: { label: "Draft", tone: NEUTRAL },
  PENDING_DELETION: { label: "Being deleted", tone: NEUTRAL },
  DELETED: { label: "Deleted", tone: NEUTRAL },
  LIMIT_EXCEEDED: { label: "Limit reached", tone: NEUTRAL },
};

export const statusLook = (status: string) =>
  STATUS_LOOK[status] ?? { label: status.charAt(0) + status.slice(1).toLowerCase().replace(/_/g, " "), tone: NEUTRAL };

export const canFix = (t: Template) => EDITABLE.has(t.status) && t.status !== "APPROVED";
export const canUse = (t: Template) => t.status === "APPROVED" && t.channel === "whatsapp";
/** Synced templates can carry Meta parts the builder can't model; copying would drop them. */
export const canDuplicate = (t: Template) => !t.components?.unsupported?.length;
export const fixLabel = (t: Template) =>
  t.status === "DRAFT" ? "Finish and submit" : t.status === "PAUSED" ? "Edit message" : "Fix and resubmit";

export const GROUPS = {
  all: { label: "All", match: () => true },
  approved: { label: "Approved", match: (s: string) => s === "APPROVED" },
  review: { label: "In review", match: (s: string) => s === "PENDING" || s === "IN_APPEAL" },
  attention: { label: "Needs attention", match: (s: string) => ["REJECTED", "PAUSED", "DISABLED"].includes(s) },
} as const;
export type Group = keyof typeof GROUPS;

// Codes Meta accepts for the languages most businesses message in; the list is a convenience, not a limit.
export const LANGUAGES = [
  "en_US", "en_GB", "hi", "mr", "ta", "te", "bn", "gu", "kn", "ml", "pa", "ur",
  "es", "pt_BR", "fr", "de", "it", "ar", "id", "tr", "ru", "ja", "ko", "zh_CN",
];

/** "hi" -> "Hindi"; with `full`, "en_US" -> "English (United States)". */
export function languageLabel(code: string, full = false) {
  try {
    const names = new Intl.DisplayNames(["en"], { type: "language", languageDisplay: "standard" });
    return names.of(full ? code.replace("_", "-") : code.split(/[_-]/)[0]) ?? code;
  } catch {
    return code;
  }
}

export const categoryLabel = (category: string) => category.charAt(0) + category.slice(1).toLowerCase();

export const QUALITY: Record<string, { dot: string; label: string; text: string }> = {
  GREEN: { dot: "#22A04B", label: "High quality", text: "High quality: few people block or report it." },
  YELLOW: {
    dot: "#E0A100",
    label: "Medium quality",
    text: "Medium quality: some people block it. Send it to people who are more likely to want it.",
  },
  RED: {
    dot: "#D93636",
    label: "Low quality",
    text: "Low quality: many people block or report it, so Meta may pause it.",
  },
};

export const QUALITY_UNRATED = "Meta gives a quality rating after it's been sent a few times.";

type Explanation = { title: string; short: string; plain: string; next: string; raw: string | null };

const REJECTIONS: Record<string, Pick<Explanation, "short" | "plain" | "next">> = {
  INVALID_FORMAT: {
    short: "Rejected: the formatting doesn't meet Meta's rules.",
    plain:
      "The message doesn't follow Meta's formatting rules. Usually a variable sits at the very start or end, or the variables aren't numbered in order.",
    next: "Add a few words before the first variable and after the last one, check the numbering, then resubmit.",
  },
  ABUSIVE_CONTENT: {
    short: "Rejected: Meta found the wording abusive.",
    plain: "Meta flagged the wording as abusive or threatening.",
    next: "Rewrite it in a neutral, polite tone, then resubmit.",
  },
  INCORRECT_CATEGORY: {
    short: "Rejected: it's in the wrong category.",
    plain:
      "The message doesn't fit the category it was filed under, for example offers inside a Utility template.",
    next: "Switch to the category Meta expects (usually Marketing for offers), then resubmit.",
  },
  TAG_CONTENT_MISMATCH: {
    short: "Rejected: it's in the wrong category.",
    plain:
      "The message doesn't fit the category it was filed under, for example offers inside a Utility template.",
    next: "Switch to the category Meta expects (usually Marketing for offers), then resubmit.",
  },
  SCAM: {
    short: "Rejected: Meta thinks it looks like a scam.",
    plain: "Meta thinks the message looks like a scam, or asks for sensitive details such as passwords or payments.",
    next: "Remove requests for personal data or payments and any claim that sounds too good to be true, then resubmit.",
  },
};

/** What Meta's verdict means in everyday words, or null for templates with nothing to fix. */
export function explain(t: Template): Explanation | null {
  const code = t.rejected_reason?.trim() ?? "";
  const raw = code && code.toUpperCase() !== "NONE" ? code : null;

  if (t.status === "PAUSED") {
    return {
      title: "Paused by Meta",
      short: "Paused for a few hours: people blocked it often.",
      plain:
        "Meta paused this for a few hours because many people blocked or reported it. If it happens three times, Meta disables it for good.",
      next: "Send it less often, or only to people who are likely to want it. Campaigns using it will skip it until it's back.",
      raw,
    };
  }
  if (t.status === "DISABLED") {
    return {
      title: "Disabled by Meta",
      short: "Disabled: Meta turned it off for good.",
      plain: "Meta turned this template off after repeated low quality. It can't be sent anymore.",
      next: "Create a new template with improved wording.",
      raw,
    };
  }
  if (t.status === "REJECTED") {
    const known = REJECTIONS[code.split(":")[0].trim().toUpperCase()];
    return {
      title: "Why Meta said no",
      ...(known ?? {
        short: "Rejected: Meta didn't approve it.",
        plain: "Meta didn't approve this message.",
        next: "Check the wording against Meta's template rules, edit it, then resubmit.",
      }),
      raw,
    };
  }
  return null;
}

/** Meta's template history, as far as the stored timestamps go. */
export function historyOf(t: Template): { dot: string; what: string; when: string }[] {
  const rows = [{ dot: "#AEAEB2", what: "Created", when: shortDate(t.created_at) }];
  if (t.meta_template_id) rows.push({ dot: "#E0A100", what: "Sent to Meta for review", when: shortDate(t.created_at) });

  const changed = t.status_updated_at ?? t.updated_at;
  const outcome: Record<string, [string, string]> = {
    APPROVED: ["#22A04B", "Approved by Meta"],
    REJECTED: ["#D93636", "Rejected by Meta"],
    PAUSED: ["#D93636", "Paused by Meta for low quality"],
    DISABLED: ["#D93636", "Disabled by Meta"],
    IN_APPEAL: ["#E0A100", "Appealed. Meta is re-checking"],
  };
  const hit = outcome[t.status];
  if (hit) rows.push({ dot: hit[0], what: hit[1], when: ago(changed) });
  return rows;
}

export function shortDate(iso: string | null | undefined) {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" });
}

export function ago(iso: string | null | undefined) {
  if (!iso) return "—";
  const minutes = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days === 1) return "1 day ago";
  return days < 30 ? `${days} days ago` : shortDate(iso);
}

export const lastChanged = (t: Template) => t.status_updated_at ?? t.updated_at;

// Icon paths from the design. They say what a template is for; the tile colour says its category.
const ICONS = {
  bag: "M5.5 8h13l-1 11.5a1 1 0 0 1-1 .9H7.5a1 1 0 0 1-1-.9zM9 8V6.5a3 3 0 0 1 6 0V8M9.5 14l2 2 3.5-3.5",
  tag: "M3.5 4.5h8l9 9-8 8-9-9zM9 8.5a1.2 1.2 0 1 1-2.4 0 1.2 1.2 0 0 1 2.4 0z",
  cart: "M3.5 4.5h2.2l2.1 10.5h10.4l1.8-7.5H6.6M10.2 19.5a1.2 1.2 0 1 1-2.4 0 1.2 1.2 0 0 1 2.4 0zM18.2 19.5a1.2 1.2 0 1 1-2.4 0 1.2 1.2 0 0 1 2.4 0z",
  lock: "M7.5 10.5V8a4.5 4.5 0 0 1 9 0v2.5M7 10.5h10a1.5 1.5 0 0 1 1.5 1.5v7a1.5 1.5 0 0 1-1.5 1.5H7A1.5 1.5 0 0 1 5.5 19v-7A1.5 1.5 0 0 1 7 10.5zM12 14.5v2",
  cards: "M9.5 5h5a1.5 1.5 0 0 1 1.5 1.5v11a1.5 1.5 0 0 1-1.5 1.5h-5A1.5 1.5 0 0 1 8 17.5v-11A1.5 1.5 0 0 1 9.5 5zM4.5 7.5v9M19.5 7.5v9",
  timer: "M12 20.5a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM12 10v3.5l2.2 1.4M10 3h4M17.6 6.4l1.4-1.4",
  gift: "M4.5 9h15v3.5h-15zM5.5 12.5h13v7a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1zM12 9v11.5M12 9C11 6 7.5 5 7.5 7.2 7.5 9 12 9 12 9zM12 9c1-3 4.5-4 4.5-1.8C16.5 9 12 9 12 9z",
  star: "M12 4l2.4 4.9 5.4.8-3.9 3.8.9 5.4L12 16.4l-4.8 2.5.9-5.4-3.9-3.8 5.4-.8z",
  phone: "M7 4h2.5l1.5 4-2 1.3a10 10 0 0 0 5.7 5.7L16 13l4 1.5V17a2.5 2.5 0 0 1-2.5 2.5A14 14 0 0 1 4.5 6.5 2.5 2.5 0 0 1 7 4z",
  chat: "M6.5 4.5h11A2.5 2.5 0 0 1 20 7v7a2.5 2.5 0 0 1-2.5 2.5H12l-4.5 3.5v-3.5h-1A2.5 2.5 0 0 1 4 14V7a2.5 2.5 0 0 1 2.5-2.5zM8.5 9.5h7M8.5 12.5h4",
  alert: "M12 4 2.8 19.5h18.4zM12 10v4M12 16.8v.2",
};

const BY_TYPE: Record<string, keyof typeof ICONS> = {
  AUTHENTICATION: "lock",
  CAROUSEL: "cards",
  LIMITED_TIME_OFFER: "timer",
  CALL_PERMISSION_REQUEST: "phone",
  CATALOG: "bag",
  MPM: "bag",
  SPM: "bag",
};

const BY_NAME: [RegExp, keyof typeof ICONS][] = [
  [/code|otp|verif|login/, "lock"],
  [/cart|abandon/, "cart"],
  [/gift|win_?back|reward|loyal/, "gift"],
  [/sale|offer|discount|deal|promo/, "tag"],
  [/feedback|rate|review|survey/, "star"],
  [/remind|appoint|call|booking/, "phone"],
  [/order|ship|deliver|confirm|invoice|receipt/, "bag"],
];

/** Icon and tile colours for a template: the icon says what it is for, the tile its category. */
export function look(t: Pick<Template, "name" | "category" | "components">) {
  const type = t.components?.type ?? "STANDARD";
  const name = t.name.toLowerCase();
  const icon = ICONS[BY_TYPE[type] ?? BY_NAME.find(([re]) => re.test(name))?.[1] ?? "chat"];
  if (t.category === "AUTHENTICATION") return { icon, tile: "bg-[var(--op-solid)]", ink: "#FFB27A" };
  if (t.category === "UTILITY") return { icon, tile: "bg-[var(--op-peach-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line-2)]", ink: "var(--op-rust)" };
  return { icon, tile: "bg-[var(--op-peach)]", ink: "var(--op-rust)" };
}

export const ALERT_ICON = ICONS.alert;
