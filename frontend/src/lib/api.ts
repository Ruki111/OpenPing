// Base URL of the FastAPI backend. Same-origin by default: `/api/*` is rewritten
// to the API server in next.config.ts, which keeps the browser on one origin (no
// CORS) and the auth cookie first-party. Auth is a server-set HTTP-only cookie,
// so every request must send `credentials: "include"` (see usages).
export const API = process.env.NEXT_PUBLIC_API_URL ?? "/api";
