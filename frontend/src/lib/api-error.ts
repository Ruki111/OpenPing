/* Normalize FastAPI detail strings, Pydantic error lists, and Meta {message, title, code} errors. */
export function formatError(detail: unknown, fallback = "Something went wrong"): string {
  if (typeof detail === "string") return detail;

  if (Array.isArray(detail)) {
    return detail
      // Pydantic prefixes our own messages with "Value error, ".
      .map((d) => (typeof d === "object" && d && "msg" in d ? String(d.msg).replace(/^Value error, /, "") : String(d)))
      .join("; ");
  }

  if (detail && typeof detail === "object" && "message" in detail) {
    return String((detail as { message: unknown }).message);
  }

  return fallback;
}
