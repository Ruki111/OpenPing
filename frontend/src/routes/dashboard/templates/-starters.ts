import type { StoredTemplate } from "@/stores/template-builder";

// Ready-made templates the list offers as a head start; they open in the builder, filled in and editable.
export const STARTERS: { id: string; title: string; meta: string; template: StoredTemplate }[] = [
  {
    id: "order",
    title: "Order confirmation",
    meta: "Utility · with tracking link",
    template: {
      name: "order_confirmation",
      category: "UTILITY",
      language: "en_US",
      components: {
        type: "STANDARD",
        body: {
          text: "Hi {{1}}, your order {{2}} is confirmed. It will reach you by {{3}}. Thank you for shopping with us!",
          examples: ["Priya", "#AC-20931", "Friday"],
        },
        buttons: [
          {
            type: "URL",
            text: "Track your order",
            url: "https://example.com/orders/{{1}}",
            example: "https://example.com/orders/AC-20931",
          },
        ],
      },
    },
  },
  {
    id: "cart",
    title: "Abandoned cart",
    meta: "Marketing · brings people back",
    template: {
      name: "cart_reminder",
      category: "MARKETING",
      language: "en_US",
      components: {
        type: "STANDARD",
        body: {
          text: "Hi {{1}}, you left {{2}} in your cart. Order today and get free delivery.",
          examples: ["Priya", "a linen shirt"],
        },
        footer: { text: "Reply STOP to opt out" },
        buttons: [{ type: "URL", text: "View cart", url: "https://example.com/cart" }],
      },
    },
  },
  {
    id: "reminder",
    title: "Appointment reminder",
    meta: "Utility · with confirm buttons",
    template: {
      name: "appointment_reminder",
      category: "UTILITY",
      language: "en_US",
      components: {
        type: "STANDARD",
        body: {
          text: "Hi {{1}}, a reminder: your appointment is on {{2}} at {{3}}. Please confirm you can make it.",
          examples: ["Priya", "Friday", "4 pm"],
        },
        buttons: [
          { type: "QUICK_REPLY", text: "Confirm" },
          { type: "QUICK_REPLY", text: "Reschedule" },
        ],
      },
    },
  },
  {
    id: "code",
    title: "One-time code",
    meta: "Authentication · Meta writes it",
    template: {
      name: "login_code",
      category: "AUTHENTICATION",
      language: "en_US",
      components: {
        type: "AUTHENTICATION",
        authentication: { otp_type: "COPY_CODE", add_security_recommendation: true, code_expiration_minutes: 10 },
      },
    },
  },
];
