import { useState } from "react";

import { coordinatesError, parseCoordinates, parsePlaceName } from "@/lib/coordinates";

export type PastedLocation = { latitude: string; longitude: string; name: string; address: string };

/** Fills in a location from a pasted Google Maps link or "lat, lng". It's a new place, so the old name and address go. */
export function LocationPaste({ onFound, labelClass, inputClass }: { onFound: (place: PastedLocation) => void; labelClass: string; inputClass: string }) {
  const [text, setText] = useState("");
  const [error, setError] = useState("");

  function read(value: string) {
    setText(value);
    const found = value.trim() ? parseCoordinates(value) : null;
    setError(value.trim() && !found ? coordinatesError(value) : "");
    if (!found) return;
    onFound({ latitude: found[0], longitude: found[1], name: parsePlaceName(value) ?? "", address: "" });
    setText("");
  }

  return (
    <label className="flex flex-col gap-1.5">
      <span className={labelClass}>Paste a Google Maps link</span>
      <input type="text" value={text} onChange={(e) => read(e.target.value)} placeholder="https://www.google.com/maps/place/…" className={inputClass} />
      {error && <span role="alert" className="text-xs text-[var(--op-warn)]">{error}</span>}
    </label>
  );
}
