import { create } from "zustand";

export type TemplateCategory = "MARKETING" | "UTILITY" | "AUTHENTICATION";
export type ParameterFormat = "POSITIONAL" | "NAMED";
export type HeaderFormat =
  | "NONE"
  | "TEXT"
  | "IMAGE"
  | "VIDEO"
  | "DOCUMENT"
  | "LOCATION";
export type CardHeaderFormat = "IMAGE" | "VIDEO" | "PRODUCT";
export type ButtonType =
  | "QUICK_REPLY"
  | "URL"
  | "PHONE_NUMBER"
  | "COPY_CODE"
  | "FLOW"
  | "VOICE_CALL";
export type OtpType = "COPY_CODE" | "ONE_TAP" | "ZERO_TAP";

// Meta has no `type` field on a template — the shape is implied by which
// components are present. Naming it is what lets one builder render eight
// different forms, and lets the list say what a row actually is.
export type TemplateType =
  | "STANDARD"
  | "AUTHENTICATION"
  | "CAROUSEL"
  | "LIMITED_TIME_OFFER"
  | "CATALOG"
  | "MPM"
  | "SPM"
  | "CALL_PERMISSION_REQUEST";

export interface TemplateButton {
  type: ButtonType;
  text: string;
  url?: string;
  phone_number?: string;
  example?: string;
  flow_id?: string;
  flow_action?: "NAVIGATE" | "DATA_EXCHANGE";
  navigate_screen?: string | null;
}

// Meta wants quick replies grouped; keep them together after the other
// buttons whatever order they were added in.
const groupQuickReplies = (buttons: TemplateButton[]) => [
  ...buttons.filter((b) => b.type !== "QUICK_REPLY"),
  ...buttons.filter((b) => b.type === "QUICK_REPLY"),
];

export interface SupportedApp {
  package_name: string;
  signature_hash: string;
}

export interface CarouselCard {
  headerFormat: CardHeaderFormat;
  headerExample: string;
  bodyText: string;
  bodyExamples: string[];
  buttons: TemplateButton[];
}

// Per-type caps from the WhatsApp template spec.
export const BUTTON_TYPE_LIMITS: Record<ButtonType, number> = {
  QUICK_REPLY: 10,
  URL: 2,
  PHONE_NUMBER: 1,
  COPY_CODE: 1,
  FLOW: 1,
  VOICE_CALL: 1,
};

export const TEMPLATE_TYPE_LABELS: Record<TemplateType, string> = {
  STANDARD: "Standard",
  AUTHENTICATION: "Authentication (OTP)",
  CAROUSEL: "Carousel",
  LIMITED_TIME_OFFER: "Limited-time offer",
  CATALOG: "Catalog",
  MPM: "Multi-product",
  SPM: "Single product",
  CALL_PERMISSION_REQUEST: "Call permission request",
};

export const TEMPLATE_TYPE_HINTS: Record<TemplateType, string> = {
  STANDARD: "Header, body, footer, and up to 10 buttons.",
  AUTHENTICATION: "One-time passcode. Meta writes the copy; you pick delivery.",
  CAROUSEL: "2–10 scrollable cards under one message.",
  LIMITED_TIME_OFFER: "Body with a countdown. No footer, no desktop support.",
  CATALOG: "Links to your WhatsApp catalog with a fixed “View catalog” button.",
  MPM: "Up to 30 products across 10 sections, picked when you send.",
  SPM: "One product card pulled from your catalog.",
  CALL_PERMISSION_REQUEST: "Asks permission to call. No other buttons allowed.",
};

// Which pieces each type accepts. Everything here is enforced again on the
// API — this only keeps the form from offering a field Meta would reject.
export const TYPE_RULES: Record<
  TemplateType,
  {
    categories: TemplateCategory[];
    headers: HeaderFormat[];
    headerRequired?: boolean;
    bodyMax: number;
    footer: boolean;
    buttons: ButtonType[];
  }
> = {
  STANDARD: {
    categories: ["MARKETING", "UTILITY"],
    headers: ["NONE", "TEXT", "IMAGE", "VIDEO", "DOCUMENT", "LOCATION"],
    bodyMax: 1024,
    footer: true,
    buttons: ["QUICK_REPLY", "URL", "PHONE_NUMBER", "COPY_CODE", "FLOW", "VOICE_CALL"],
  },
  AUTHENTICATION: {
    categories: ["AUTHENTICATION"],
    headers: [],
    bodyMax: 0,
    footer: false,
    buttons: [],
  },
  CAROUSEL: {
    categories: ["MARKETING"],
    headers: [],
    bodyMax: 1024,
    footer: false,
    buttons: [],
  },
  LIMITED_TIME_OFFER: {
    categories: ["MARKETING"],
    headers: ["NONE", "IMAGE", "VIDEO"],
    bodyMax: 600,
    footer: false,
    buttons: ["URL", "COPY_CODE"],
  },
  CATALOG: {
    categories: ["MARKETING"],
    headers: [],
    bodyMax: 1024,
    footer: true,
    buttons: [],
  },
  MPM: {
    categories: ["MARKETING"],
    headers: ["TEXT"],
    headerRequired: true,
    bodyMax: 1024,
    footer: true,
    buttons: [],
  },
  SPM: {
    categories: ["MARKETING"],
    headers: [],
    bodyMax: 160,
    footer: true,
    buttons: [],
  },
  CALL_PERMISSION_REQUEST: {
    categories: ["MARKETING", "UTILITY"],
    headers: ["NONE", "TEXT", "IMAGE", "VIDEO", "DOCUMENT"],
    bodyMax: 1024,
    footer: true,
    buttons: [],
  },
};

const VARIABLE_PATTERN = /\{\{\s*([A-Za-z0-9_]+)\s*\}\}/g;

/** Placeholder names in order of first appearance, de-duplicated. */
export function variableTokens(text: string): string[] {
  const seen = new Set<string>();
  for (const match of text.matchAll(VARIABLE_PATTERN)) seen.add(match[1]);
  return [...seen];
}

/** The next placeholder to insert, in whichever format the template uses. */
export function nextVariable(text: string, format: ParameterFormat): string {
  if (format === "NAMED") return "{{parameter_name}}";
  const numbers = variableTokens(text)
    .filter((token) => /^\d+$/.test(token))
    .map(Number);
  return `{{${numbers.length ? Math.max(...numbers) + 1 : 1}}}`;
}

/** Pad or trim examples to one per distinct variable, in text order. */
function alignExamples(text: string, examples: string[]): string[] {
  return variableTokens(text).map((_, index) => examples[index] ?? "");
}

export const emptyCard = (headerFormat: CardHeaderFormat = "IMAGE"): CarouselCard => ({
  headerFormat,
  headerExample: "",
  bodyText: "",
  bodyExamples: [],
  buttons: [],
});

interface Authentication {
  otpType: OtpType;
  buttonText: string;
  autofillText: string;
  addSecurityRecommendation: boolean;
  codeExpirationMinutes: string;
  supportedApps: SupportedApp[];
  zeroTapTermsAccepted: boolean;
}

interface TemplateBuilderState {
  name: string;
  category: TemplateCategory;
  language: string;
  templateType: TemplateType;
  parameterFormat: ParameterFormat;
  subCategory: string;
  ttlSeconds: string;

  headerFormat: HeaderFormat;
  headerText: string;
  headerExample: string;
  bodyText: string;
  bodyExamples: string[];
  footerText: string;
  buttons: TemplateButton[];

  authentication: Authentication;
  cards: CarouselCard[];
  offerText: string;
  offerHasExpiration: boolean;

  setName: (name: string) => void;
  setCategory: (category: TemplateCategory) => void;
  setLanguage: (language: string) => void;
  setTemplateType: (type: TemplateType) => void;
  setParameterFormat: (format: ParameterFormat) => void;
  setSubCategory: (value: string) => void;
  setTtlSeconds: (value: string) => void;
  setHeaderFormat: (format: HeaderFormat) => void;
  setHeaderText: (text: string) => void;
  setHeaderExample: (value: string) => void;
  setBodyText: (text: string) => void;
  setBodyExample: (index: number, value: string) => void;
  setFooterText: (text: string) => void;
  addButton: (type: ButtonType) => void;
  updateButton: (index: number, patch: Partial<TemplateButton>) => void;
  removeButton: (index: number) => void;

  setAuthentication: (patch: Partial<Authentication>) => void;
  addSupportedApp: () => void;
  updateSupportedApp: (index: number, patch: Partial<SupportedApp>) => void;
  removeSupportedApp: (index: number) => void;

  addCard: () => void;
  updateCard: (index: number, patch: Partial<CarouselCard>) => void;
  removeCard: (index: number) => void;
  addCardButton: (index: number, type: ButtonType) => void;
  updateCardButton: (
    cardIndex: number,
    buttonIndex: number,
    patch: Partial<TemplateButton>,
  ) => void;
  removeCardButton: (cardIndex: number, buttonIndex: number) => void;

  setOfferText: (text: string) => void;
  setOfferHasExpiration: (value: boolean) => void;

  reset: () => void;
  hydrate: (template: StoredTemplate) => void;
  buildPayload: () => Record<string, unknown>;
}

const initialAuthentication: Authentication = {
  otpType: "COPY_CODE",
  buttonText: "",
  autofillText: "",
  addSecurityRecommendation: false,
  codeExpirationMinutes: "",
  supportedApps: [],
  zeroTapTermsAccepted: false,
};

const initialState = {
  name: "",
  category: "MARKETING" as TemplateCategory,
  language: "en_US",
  templateType: "STANDARD" as TemplateType,
  parameterFormat: "POSITIONAL" as ParameterFormat,
  subCategory: "",
  ttlSeconds: "",
  headerFormat: "NONE" as HeaderFormat,
  headerText: "",
  headerExample: "",
  bodyText: "",
  bodyExamples: [] as string[],
  footerText: "",
  buttons: [] as TemplateButton[],
  authentication: initialAuthentication,
  cards: [emptyCard(), emptyCard()],
  offerText: "",
  offerHasExpiration: true,
};

/** The `components` blob the API stores and returns, plus its sibling fields. */
export interface StoredTemplate {
  name: string;
  category: TemplateCategory;
  language: string;
  components: {
    type?: TemplateType;
    header?: { format: string; text?: string | null; example?: string | null } | null;
    body?: { text: string; examples: string[] };
    footer?: { text: string } | null;
    buttons?: TemplateButton[];
    authentication?: {
      otp_type?: OtpType;
      button_text?: string | null;
      autofill_text?: string | null;
      add_security_recommendation?: boolean;
      code_expiration_minutes?: number | null;
      supported_apps?: SupportedApp[];
      zero_tap_terms_accepted?: boolean;
    } | null;
    carousel?: {
      header?: { format: string; example?: string | null } | null;
      body?: { text: string; examples: string[] } | null;
      buttons?: TemplateButton[];
    }[];
    limited_time_offer?: { text: string; has_expiration: boolean } | null;
  } | null;
}

function payloadFor(state: TemplateBuilderState): Record<string, unknown> {
  const type = state.templateType;
  const rules = TYPE_RULES[type];

  const base: Record<string, unknown> = {
    name: state.name.trim(),
    category: state.category,
    language: state.language.trim(),
    template_type: type,
    parameter_format: state.parameterFormat,
    sub_category:
      state.category === "UTILITY" && state.subCategory ? state.subCategory : null,
    message_send_ttl_seconds: state.ttlSeconds ? Number(state.ttlSeconds) : null,
  };

  if (type === "AUTHENTICATION") {
    const auth = state.authentication;
    const autofill = auth.otpType !== "COPY_CODE";
    return {
      ...base,
      authentication: {
        otp_type: auth.otpType,
        button_text: auth.buttonText.trim() || null,
        autofill_text: autofill ? auth.autofillText.trim() || null : null,
        add_security_recommendation: auth.addSecurityRecommendation,
        code_expiration_minutes: auth.codeExpirationMinutes
          ? Number(auth.codeExpirationMinutes)
          : null,
        supported_apps: autofill ? auth.supportedApps : [],
        zero_tap_terms_accepted:
          auth.otpType === "ZERO_TAP" && auth.zeroTapTermsAccepted,
      },
    };
  }

  const wantsHeader =
    state.headerFormat !== "NONE" && rules.headers.includes(state.headerFormat);

  return {
    ...base,
    header: wantsHeader
      ? {
          format: state.headerFormat,
          text: state.headerFormat === "TEXT" ? state.headerText : null,
          example: state.headerExample.trim() || null,
        }
      : null,
    body: {
      text: state.bodyText,
      examples: alignExamples(state.bodyText, state.bodyExamples),
    },
    footer:
      rules.footer && state.footerText.trim() ? { text: state.footerText.trim() } : null,
    buttons: rules.buttons.length
      ? groupQuickReplies(
          state.buttons.filter((button) => rules.buttons.includes(button.type)),
        )
      : [],
    carousel:
      type === "CAROUSEL"
        ? state.cards.map((card) => ({
            header: {
              format: card.headerFormat,
              example: card.headerExample.trim() || null,
            },
            body:
              card.headerFormat === "PRODUCT" || !card.bodyText.trim()
                ? null
                : {
                    text: card.bodyText,
                    examples: alignExamples(card.bodyText, card.bodyExamples),
                  },
            buttons: groupQuickReplies(card.buttons),
          }))
        : [],
    limited_time_offer:
      type === "LIMITED_TIME_OFFER"
        ? { text: state.offerText, has_expiration: state.offerHasExpiration }
        : null,
  };
}

function stateFor(template: StoredTemplate) {
  const components = template.components ?? {};
  const type = components.type ?? "STANDARD";
  const auth = components.authentication;
  const cards = components.carousel ?? [];

  return {
    ...initialState,
    name: template.name,
    category: template.category,
    language: template.language,
    templateType: type,
    // A named-parameter template gives itself away: its placeholders are words.
    parameterFormat: variableTokens(components.body?.text ?? "").some((token) =>
      /^\d+$/.test(token),
    )
      ? ("POSITIONAL" as ParameterFormat)
      : variableTokens(components.body?.text ?? "").length
        ? ("NAMED" as ParameterFormat)
        : ("POSITIONAL" as ParameterFormat),
    headerFormat: (components.header?.format ?? "NONE") as HeaderFormat,
    headerText: components.header?.text ?? "",
    headerExample: components.header?.example ?? "",
    bodyText: components.body?.text ?? "",
    bodyExamples: components.body?.examples ?? [],
    footerText: components.footer?.text ?? "",
    buttons: components.buttons ?? [],
    authentication: auth
      ? {
          otpType: auth.otp_type ?? "COPY_CODE",
          buttonText: auth.button_text ?? "",
          autofillText: auth.autofill_text ?? "",
          addSecurityRecommendation: auth.add_security_recommendation ?? false,
          codeExpirationMinutes:
            auth.code_expiration_minutes != null
              ? String(auth.code_expiration_minutes)
              : "",
          supportedApps: auth.supported_apps ?? [],
          zeroTapTermsAccepted: auth.zero_tap_terms_accepted ?? false,
        }
      : initialAuthentication,
    cards: cards.length
      ? cards.map((card) => ({
          headerFormat: (card.header?.format ?? "IMAGE") as CardHeaderFormat,
          headerExample: card.header?.example ?? "",
          bodyText: card.body?.text ?? "",
          bodyExamples: card.body?.examples ?? [],
          buttons: card.buttons ?? [],
        }))
      : initialState.cards,
    offerText: components.limited_time_offer?.text ?? "",
    offerHasExpiration: components.limited_time_offer?.has_expiration ?? true,
  };
}

export const useTemplateBuilder = create<TemplateBuilderState>((set, get) => ({
  ...initialState,
  setName: (name) => set({ name }),
  setCategory: (category) => set({ category }),
  setLanguage: (language) => set({ language }),
  setTemplateType: (templateType) =>
    set((state) => {
      const rules = TYPE_RULES[templateType];
      return {
        templateType,
        // Snap category and header to something this type actually allows,
        // rather than leaving a combination the API will refuse.
        category: rules.categories.includes(state.category)
          ? state.category
          : rules.categories[0],
        headerFormat: rules.headers.includes(state.headerFormat)
          ? state.headerFormat
          : (rules.headers[0] ?? "NONE"),
      };
    }),
  setParameterFormat: (parameterFormat) => set({ parameterFormat }),
  setSubCategory: (subCategory) => set({ subCategory }),
  setTtlSeconds: (ttlSeconds) => set({ ttlSeconds }),
  setHeaderFormat: (headerFormat) => set({ headerFormat }),
  setHeaderText: (headerText) => set({ headerText }),
  setHeaderExample: (headerExample) => set({ headerExample }),
  setBodyText: (bodyText) => set({ bodyText }),
  setBodyExample: (index, value) =>
    set((state) => {
      const bodyExamples = alignExamples(state.bodyText, state.bodyExamples);
      bodyExamples[index] = value;
      return { bodyExamples };
    }),
  setFooterText: (footerText) => set({ footerText }),
  addButton: (type) =>
    set((state) => {
      const countOfType = state.buttons.filter((b) => b.type === type).length;
      if (state.buttons.length >= 10 || countOfType >= BUTTON_TYPE_LIMITS[type]) {
        return state;
      }
      const fresh: TemplateButton =
        type === "FLOW"
          ? { type, text: "", flow_id: "", flow_action: "NAVIGATE", navigate_screen: "" }
          : { type, text: "" };
      return { buttons: [...state.buttons, fresh] };
    }),
  updateButton: (index, patch) =>
    set((state) => ({
      buttons: state.buttons.map((b, i) => (i === index ? { ...b, ...patch } : b)),
    })),
  removeButton: (index) =>
    set((state) => ({ buttons: state.buttons.filter((_, i) => i !== index) })),

  setAuthentication: (patch) =>
    set((state) => ({ authentication: { ...state.authentication, ...patch } })),
  addSupportedApp: () =>
    set((state) =>
      state.authentication.supportedApps.length >= 5
        ? state
        : {
            authentication: {
              ...state.authentication,
              supportedApps: [
                ...state.authentication.supportedApps,
                { package_name: "", signature_hash: "" },
              ],
            },
          },
    ),
  updateSupportedApp: (index, patch) =>
    set((state) => ({
      authentication: {
        ...state.authentication,
        supportedApps: state.authentication.supportedApps.map((app, i) =>
          i === index ? { ...app, ...patch } : app,
        ),
      },
    })),
  removeSupportedApp: (index) =>
    set((state) => ({
      authentication: {
        ...state.authentication,
        supportedApps: state.authentication.supportedApps.filter((_, i) => i !== index),
      },
    })),

  addCard: () =>
    set((state) =>
      state.cards.length >= 10
        ? state
        : // Meta requires every card to carry the same components, so a new
          // card copies the shape of the first one rather than starting blank.
          {
            cards: [
              ...state.cards,
              {
                ...emptyCard(state.cards[0]?.headerFormat ?? "IMAGE"),
                buttons: (state.cards[0]?.buttons ?? []).map((button) => ({
                  ...button,
                })),
              },
            ],
          },
    ),
  updateCard: (index, patch) =>
    set((state) => ({
      cards: state.cards.map((card, i) => (i === index ? { ...card, ...patch } : card)),
    })),
  removeCard: (index) =>
    set((state) =>
      state.cards.length <= 2
        ? state
        : { cards: state.cards.filter((_, i) => i !== index) },
    ),
  addCardButton: (index, type) =>
    set((state) => ({
      cards: state.cards.map((card, i) =>
        i === index && card.buttons.length < 2
          ? { ...card, buttons: [...card.buttons, { type, text: "" }] }
          : card,
      ),
    })),
  updateCardButton: (cardIndex, buttonIndex, patch) =>
    set((state) => ({
      cards: state.cards.map((card, i) =>
        i === cardIndex
          ? {
              ...card,
              buttons: card.buttons.map((button, j) =>
                j === buttonIndex ? { ...button, ...patch } : button,
              ),
            }
          : card,
      ),
    })),
  removeCardButton: (cardIndex, buttonIndex) =>
    set((state) => ({
      cards: state.cards.map((card, i) =>
        i === cardIndex
          ? { ...card, buttons: card.buttons.filter((_, j) => j !== buttonIndex) }
          : card,
      ),
    })),

  setOfferText: (offerText) => set({ offerText }),
  setOfferHasExpiration: (offerHasExpiration) => set({ offerHasExpiration }),

  reset: () => set(initialState),
  hydrate: (template) => set(stateFor(template)),
  buildPayload: () => payloadFor(get()),
}));
