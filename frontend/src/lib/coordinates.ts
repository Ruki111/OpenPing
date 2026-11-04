const NUMBER = String.raw`-?\d{1,3}(?:\.\d+)?`;
const DECIMAL = String.raw`-?\d{1,3}\.\d+`;
const GAP = String.raw`(?:\s|\+|%20)*`;
// The pair must fill its value or path segment: in "12, 5th Main Rd" the 12 and 5 are an address.
const END = String.raw`(?=\s*$|[&/?#])`;

// Most exact first: !3d!4d is the place's own pin, @ is only where the map was centred.
const PATTERNS = [
  new RegExp(String.raw`^\s*(${NUMBER})\s*,\s*(${NUMBER})\s*$`),
  new RegExp(String.raw`!3d(${DECIMAL})!4d(${DECIMAL})`),
  new RegExp(String.raw`[?&](?:q|query|ll|destination|daddr)=(${NUMBER})(?:,|%2C)${GAP}(${NUMBER})${END}`),
  new RegExp(String.raw`/maps/(?:search|place)/+(${NUMBER})(?:,|%2C)${GAP}(${NUMBER})${END}`),
  new RegExp(String.raw`@(${DECIMAL}),(${DECIMAL})`),
];

/** Coordinates from "lat, lng" or a full Google Maps link. */
export function parseCoordinates(text: string): [string, string] | null {
  // /maps/dir/start/end/: only the end is the place. A named end has no coordinates of its own,
  // and @ there is just the map's centre.
  const stops = text.match(/\/maps\/dir\/([^?@]*)/)?.[1].split("/").filter(Boolean);
  if (stops?.length) text = stops[stops.length - 1].replace(/%2C/gi, ",").replace(/\+/g, " ");
  for (const re of stops?.length ? PATTERNS.slice(0, 1) : PATTERNS) {
    const m = text.match(re);
    if (m && Math.abs(Number(m[1])) <= 90 && Math.abs(Number(m[2])) <= 180) return [m[1], m[2]];
  }
  return null;
}

/** The place's name from a Google Maps /place/ link, if it has one. */
export function parsePlaceName(text: string): string | undefined {
  const raw = text.match(/\/maps\/place\/([^/@?]+)/)?.[1];
  if (!raw) return undefined;
  try {
    const name = decodeURIComponent(raw.replace(/\+/g, " ")).trim();
    return name && !parseCoordinates(name) ? name : undefined;
  } catch {
    return undefined;
  }
}

/** Why a pasted text gave no coordinates. Short links only resolve through Google, so they aren't read here. */
export const coordinatesError = (text: string) =>
  /goo\.gl|maps\.app/.test(text)
    ? "Short links can't be read. Open the link, then copy the full link from your browser's address bar."
    : "No location found. Paste a full Google Maps link, or coordinates like 19.0596, 72.8295.";
