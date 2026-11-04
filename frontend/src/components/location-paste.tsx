import { useState } from "react";

import { coordinatesError, parseCoordinates, parsePlaceName } from "@/lib/coordinates";

export type PastedLocation = { latitude: string; longitude: string; name: string; address: string };

/** Fills in a location from a pasted Google Maps link or "lat, lng". It's a new place, so the old name and address go. */
export function LocationPaste({ onFound, labelClass, inputClass }: { onFound: (place: PastedLocation) => void; labelClass: string; inputClass: string }) {
  const [text, setText] = useState("");
  const [error, setError] = useState("");

  function read(value: string) {
    setText(value);
    // Not on every keystroke: "19.0596, 7" is already valid on the way to "19.0596, 72.8295".
    const found = value.trim() ? parseCoordinates(value) : null;
    setError(value.trim() && !found ? coordinatesError(value) : "");
    if (!found) return;
    onFound({ latitude: found[0], longitude: found[1], name: parsePlaceName(value) ?? "", address: "" });
    setText("");
  }

  return (
    <label className="flex flex-col gap-1.5">
      <span className={labelClass}>Paste a Google Maps link</span>
      <input
        type="text"
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setError("");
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
        className={inputClass}
      />
      {error && <span role="alert" className="text-xs text-[var(--op-warn)]">{error}</span>}
    </label>
  );
}
