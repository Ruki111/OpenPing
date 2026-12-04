import { useState } from "react";

import { coordinatesError, parseCoordinates, parsePlaceName } from "@/lib/coordinates";

export type PastedLocation = { latitude: string; longitude: string; name: string; address: string };

/** Fills in a location from a pasted Google Maps link or "lat, lng". It's a new place, so the old name and address go. */
export function LocationPaste({ onFound, labelClass, inputClass }: { onFound: (place: PastedLocation) => void; labelClass: string; inputClass: string }) {
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  // The link stays in the box once read, with a line saying what was found.
  const [found, setFound] = useState("");

  function read(value: string) {
    setText(value);
    // Not on every keystroke: "19.0596, 7" is already valid on the way to "19.0596, 72.8295".
    const found = value.trim() ? parseCoordinates(value) : null;
    setError(value.trim() && !found ? coordinatesError(value) : "");
    if (!found) return;
    const name = parsePlaceName(value) ?? "";
    onFound({ latitude: found[0], longitude: found[1], name, address: "" });
    setFound(`${name ? `${name} · ` : ""}${found[0]}, ${found[1]}`);
  }

  return (
    <label className="flex flex-col gap-1.5">
      <span className={labelClass}>Paste a Google Maps link</span>
      <span className="relative flex">
      <input
        type="text"
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setError("");
          setFound("");
        }}
        onPaste={(e) => {
          e.preventDefault();
          read(e.clipboardData.getData("text"));
        }}
        onBlur={() => read(text)}
        onKeyDown={(e) => {
          if (e.key !== "Enter") return;
          e.preventDefault();
          read(text);
        }}
        placeholder="https://www.google.com/maps/place/…"
        className={`${inputClass} w-full ${text ? "pr-9" : ""}`}
      />
      {text && (
        <button
          type="button"
          aria-label="Clear the link"
          onClick={() => {
            setText("");
            setError("");
            setFound("");
          }}
          className="absolute top-1/2 right-2 flex size-6 -translate-y-1/2 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent text-[var(--op-muted)] hover:bg-[var(--op-chip)] hover:text-[var(--op-ink)]"
        >
          <svg aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round"><path d="M6 6l12 12M18 6 6 18" /></svg>
        </button>
      )}
      </span>
      {found && (
        <span role="status" className="flex items-center gap-1.5 text-xs text-[var(--op-ok)]">
          <svg aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.8" strokeLinecap="round" strokeLinejoin="round"><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>
          <span className="min-w-0 truncate">Found {found}. Filled in below.</span>
        </span>
      )}
      {error && <span role="alert" className="text-xs text-[var(--op-warn)]">{error}</span>}
    </label>
  );
}
