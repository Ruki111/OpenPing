// /api is proxied on the app origin. Send credentials: "include" for the server-set HTTP-only
// session cookie.
export const API = import.meta.env.VITE_API_URL ?? "/api";
