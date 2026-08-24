/**
 * Turn a FastAPI `detail` into something worth showing a user.
 *
 * The API returns three shapes:
 *   - string                      HTTPException(detail="...")
 *   - [{ msg, loc, ... }]         pydantic 422 validation errors
 *   - { message, title, code }    MetaApiError.detail, on 400/502 from Graph
 */
export function formatError(detail: unknown, fallback = "Something went wrong"): string {
  if (typeof detail === "string") return detail;

  if (Array.isArray(detail)) {
    return detail
      .map((d) => (typeof d === "object" && d && "msg" in d ? String(d.msg) : String(d)))
      .join("; ");
  }

  if (detail && typeof detail === "object" && "message" in detail) {
    return String((detail as { message: unknown }).message);
  }

  return fallback;
}
