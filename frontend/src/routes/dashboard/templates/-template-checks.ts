import { TYPE_RULES, cleanTemplateName, variableTokens, type useTemplateBuilder } from "@/stores/template-builder";

type State = ReturnType<typeof useTemplateBuilder.getState>;

export type Check = { ok: boolean; label: string; why: string };

const MEDIA = ["IMAGE", "VIDEO", "DOCUMENT"];
const TOKEN = String.raw`\{\{\s*[A-Za-z0-9_]+\s*\}\}`;
const STARTS_WITH_VARIABLE = new RegExp(`^${TOKEN}`);
const ENDS_WITH_VARIABLE = new RegExp(`${TOKEN}[.!?]?$`);

const braced = (tokens: string[]) => tokens.map((t) => `{{${t}}}`).join(", ");

/** What Meta would bounce a template for, in the order people fix it. The API still has the last word. */
export function templateChecks(s: State, nameTaken: boolean): Check[] {
  const rules = TYPE_RULES[s.templateType];
  const isAuth = s.templateType === "AUTHENTICATION";
  const clean = cleanTemplateName(s.name);

  const checks: Check[] = [
    { ok: !!clean && !nameTaken, label: "Name is ready", why: clean ? "That name is already used." : "Give it a name." },
  ];

  if (isAuth) {
    const auth = s.authentication;
    if (auth.otpType !== "COPY_CODE") {
      checks.push({
        ok: auth.supportedApps.length > 0,
        label: "Android app is registered",
        why: `${auth.otpType === "ONE_TAP" ? "One-tap" : "Zero-tap"} needs at least one app that receives the code.`,
      });
    }
    if (auth.otpType === "ZERO_TAP") {
      checks.push({ ok: auth.zeroTapTermsAccepted, label: "Zero-tap terms accepted", why: "Meta requires you to accept the terms for zero-tap." });
    }
    if (auth.codeExpirationEnabled) {
      // Blank would submit with no expiry while the switch is on; the API takes 1–90.
      const minutes = Number(auth.codeExpirationMinutes);
      checks.push({ ok: minutes >= 1 && minutes <= 90, label: "Code expiry is set", why: "Enter 1 to 90 minutes, or turn code expiry off." });
    }
    return checks;
  }

  const body = s.bodyText.trim();
  const bodyTokens = variableTokens(s.bodyText);
  const headerTokens = s.headerFormat === "TEXT" ? variableTokens(s.headerText) : [];
  const missing = [
    ...bodyTokens.filter((_, i) => !(s.bodyExamples[i] ?? "").trim()),
    ...(headerTokens.length && !s.headerExample.trim() ? headerTokens : []),
  ];
  const numbers = bodyTokens.filter((t) => /^\d+$/.test(t)).map(Number).sort((a, b) => a - b);

  checks.push(
    { ok: body.length > 0, label: "Message is written", why: "Write the message people will read." },
    { ok: missing.length === 0, label: "Every variable has an example", why: `Give an example for ${braced(missing)}.` },
    {
      ok: !(body && (STARTS_WITH_VARIABLE.test(body) || ENDS_WITH_VARIABLE.test(body))),
      label: "Doesn't start or end with a variable",
      why: "Your message can't start or end with a personal detail. Add words before or after it.",
    },
  );
  if (s.parameterFormat === "POSITIONAL") {
    checks.push({
      ok: numbers.every((n, i) => n === i + 1),
      label: "Variables are numbered in order",
      why: "Use {{1}}, {{2}}, {{3}} without skipping.",
    });
  }

  if (rules.headerRequired) {
    checks.push({ ok: !!s.headerText.trim(), label: "Header is written", why: "This kind of message needs a text header." });
  }
  if (s.templateType === "LIMITED_TIME_OFFER") {
    checks.push({ ok: !!s.offerText.trim(), label: "Offer label is written", why: "Add the short label shown above the countdown." });
  }
  if (s.templateType === "CAROUSEL") {
    checks.push({
      ok: s.cards.every((c) => c.headerFormat === "PRODUCT" || !!c.headerExample.trim()),
      label: "Every card has a sample",
      why: "Add a sample image or video to each card so Meta can review it.",
    });
  }

  if (rules.buttons.length) {
    const buttons = s.buttons.filter((b) => rules.buttons.includes(b.type));
    const filled = buttons.every((b) => {
      if (b.type === "COPY_CODE") return !!b.example?.trim();
      if (!b.text.trim() || b.text.length > 25) return false;
      if (b.type === "URL") return !!b.url?.trim();
      if (b.type === "PHONE_NUMBER") return !!b.phone_number?.trim();
      if (b.type === "FLOW") return !!b.flow_id?.trim();
      return true;
    });
    checks.push({ ok: filled, label: "Buttons are filled in", why: "Every button needs text (25 characters max), and a link, number or code where it asks." });
  }

  if (rules.headers.includes(s.headerFormat) && MEDIA.includes(s.headerFormat)) {
    checks.push({ ok: !!s.headerExample.trim(), label: "Header sample added", why: "Upload a sample so Meta can review it." });
  }

  return checks;
}
