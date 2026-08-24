import { create } from "zustand";

export type TemplateCategory = "MARKETING" | "UTILITY" | "AUTHENTICATION";
export type HeaderFormat = "NONE" | "TEXT" | "IMAGE" | "VIDEO" | "DOCUMENT" | "LOCATION";
export type ButtonType = "QUICK_REPLY" | "URL" | "PHONE_NUMBER" | "COPY_CODE";

export interface TemplateButton {
  type: ButtonType;
  text: string;
  url?: string;
  phone_number?: string;
  example?: string;
}

// Per-type caps from the WhatsApp template spec.
export const BUTTON_TYPE_LIMITS: Record<ButtonType, number> = {
  QUICK_REPLY: 10,
  URL: 2,
  PHONE_NUMBER: 1,
  COPY_CODE: 1,
};

interface TemplateBuilderState {
  name: string;
  category: TemplateCategory;
  language: string;
  headerFormat: HeaderFormat;
  headerText: string;
  bodyText: string;
  footerText: string;
  buttons: TemplateButton[];
  setName: (name: string) => void;
  setCategory: (category: TemplateCategory) => void;
  setLanguage: (language: string) => void;
  setHeaderFormat: (format: HeaderFormat) => void;
  setHeaderText: (text: string) => void;
  setBodyText: (text: string) => void;
  setFooterText: (text: string) => void;
  addButton: (type: ButtonType) => void;
  updateButton: (index: number, patch: Partial<TemplateButton>) => void;
  removeButton: (index: number) => void;
  reset: () => void;
}

const initialState = {
  name: "",
  category: "MARKETING" as TemplateCategory,
  language: "en_US",
  headerFormat: "NONE" as HeaderFormat,
  headerText: "",
  bodyText: "",
  footerText: "",
  buttons: [] as TemplateButton[],
};

export const useTemplateBuilder = create<TemplateBuilderState>((set) => ({
  ...initialState,
  setName: (name) => set({ name }),
  setCategory: (category) => set({ category }),
  setLanguage: (language) => set({ language }),
  setHeaderFormat: (headerFormat) => set({ headerFormat }),
  setHeaderText: (headerText) => set({ headerText }),
  setBodyText: (bodyText) => set({ bodyText }),
  setFooterText: (footerText) => set({ footerText }),
  addButton: (type) =>
    set((state) => {
      const countOfType = state.buttons.filter((b) => b.type === type).length;
      if (
        state.buttons.length >= 10 ||
        countOfType >= BUTTON_TYPE_LIMITS[type]
      ) {
        return state;
      }
      return { buttons: [...state.buttons, { type, text: "" }] };
    }),
  updateButton: (index, patch) =>
    set((state) => ({
      buttons: state.buttons.map((b, i) => (i === index ? { ...b, ...patch } : b)),
    })),
  removeButton: (index) =>
    set((state) => ({ buttons: state.buttons.filter((_, i) => i !== index) })),
  reset: () => set(initialState),
}));
