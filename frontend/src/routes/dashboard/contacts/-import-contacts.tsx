import { Link } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { primaryBtn } from "@/components/op";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

const FIELDS = [
  { key: "name", label: "Name", required: true },
  { key: "phone_country_code", label: "Phone country code", required: false },
  { key: "phone_number", label: "Phone number", required: true },
  { key: "instagram_username", label: "Instagram username", required: false },
  { key: "facebook_user_id", label: "Facebook user ID", required: false },
] as const;

const NONE = "__none__"; // Radix Select can't use an empty-string value.

const normalize = (s: string) => s.trim().toLowerCase().replace(/\s+/g, "_");

const ALIASES: Record<string, string[]> = {
  name: ["name"],
  phone_country_code: ["phone_country_code", "country_code", "cc"],
  phone_number: ["phone_number", "phone", "number"],
  instagram_username: ["instagram_username", "instagram", "ig"],
  facebook_user_id: ["facebook_user_id", "facebook", "fb"],
};

class HttpError extends Error {
  constructor(
    readonly status: number,
    readonly detail: unknown,
  ) {
    super(formatError(detail, "Upload failed"));
  }
}

// The file itself is the request body; the API reads it (api/modules/uploads/reader.py).
async function sendFile(path: string, file: Blob, params: Record<string, string>) {
  const res = await fetch(`${API}${path}?${new URLSearchParams(params)}`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/octet-stream" },
    body: file,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new HttpError(res.status, data.detail);
  return data;
}

function autoGuess(headers: string[]): Record<string, string> {
  const normalized = new Map(headers.map((h) => [normalize(h), h]));
  const guess: Record<string, string> = {};
  for (const field of FIELDS) {
    for (const alias of ALIASES[field.key]) {
      const match = normalized.get(alias);
      if (match) {
        guess[field.key] = match;
        break;
      }
    }
  }
  return guess;
}

// Pick a CSV/Excel file, map its columns and import it; shared by Contacts and the new-campaign page.
// With `picked`, the caller already chose the file (its own button opened the picker), so no file input shows.
export function ImportContacts({ onDone, picked }: { onDone: (upload: { id: string | number }) => void; picked?: File }) {
  const [file, setFile] = useState<File | null>(null);
  const [headers, setHeaders] = useState<string[]>([]);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<React.ReactNode>("");
  const [result, setResult] = useState("");

  function reset() {
    setHeaders([]);
    setMapping({});
    setResult("");
    setError("");
  }

  // The Contacts panel can close mid-import and still refresh its list when it ends; leaving a
  // picked file's import means Cancel, so that one must not report back.
  const cancelled = useRef(false);
  useEffect(() => {
    cancelled.current = false;
    return () => {
      cancelled.current = !!picked;
    };
  }, [picked]);

  useEffect(() => {
    if (picked) void pick(picked);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- read the given file once
  }, []);

  async function pick(selected: File | null) {
    setFile(selected);
    reset();
    if (!selected) return;
    if (!/\.(csv|xlsx)$/i.test(selected.name)) {
      setError("Only CSV and Excel (.xlsx) files are allowed");
      return;
    }

    setLoading(true);
    try {
      // A CSV's header row is in its first megabyte; an .xlsx is a zip, so it goes whole.
      const head = /\.csv$/i.test(selected.name) ? selected.slice(0, 1024 * 1024) : selected;
      const { headers: found } = await sendFile("/contacts/uploads/headers", head, { file_name: selected.name });
      setHeaders(found);
      setMapping(autoGuess(found));
    } catch (error) {
      setError(
        error instanceof HttpError
          ? errorMessage(error.status, error.message)
          : "This file could not be read: could not reach the server.",
      );
    } finally {
      setLoading(false);
    }
  }

  const missingRequired = FIELDS.filter(
    (f) => f.required && !mapping[f.key],
  ).map((f) => f.label);

  async function onUpload() {
    if (!file) return;
    setError("");
    setResult("");
    setLoading(true);
    try {
      setResult(`Uploading ${file.name}… Keep this page open until it's sent.`);
      let { upload } = await sendFile("/contacts/uploads", file, {
        file_name: file.name.slice(0, 255),
        mapping: JSON.stringify(mapping),
      });
      while (upload.status === "IMPORTING" && !cancelled.current) {
        setResult(
          `Importing ${file.name} in the background: ${upload.rows_done.toLocaleString()} of ` +
            `${upload.rows_total.toLocaleString()} rows saved. You can leave this page.`,
        );
        await new Promise((resolve) => setTimeout(resolve, 2000));
        const poll = await fetch(`${API}/contacts/uploads/${upload.id}`, { credentials: "include" });
        if (poll.ok) upload = (await poll.json()).upload;
      }
      if (cancelled.current) return;
      if (upload.status === "FAILED") {
        setResult("");
        // rows_total is only set once the whole file arrived.
        setError(
          upload.rows_total == null
            ? "The upload stopped before the end of the file; upload it again"
            : "No valid contacts found in file",
        );
        return;
      }
      setResult(
        `${upload.file_name}: ${upload.rows_done} rows, ${upload.contacts} contacts imported.`,
      );
      onDone(upload);
    } catch (error) {
      setResult("");
      setError(
        error instanceof HttpError
          ? errorMessage(error.status, error.message)
          : "The upload stopped before the whole file was sent: could not reach the server. Upload the file again.",
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      {picked ? (
        <p className="m-0 text-sm font-medium">{picked.name}</p>
      ) : (
        <div className="flex flex-col gap-2">
          <Label htmlFor="file">File (.csv, .xlsx)</Label>
          <input
            id="file"
            type="file"
            accept=".csv,.xlsx"
            onChange={(e) => void pick(e.target.files?.[0] ?? null)}
            className="text-sm file:mr-4 file:cursor-pointer file:rounded-full file:border-[1.5px] file:border-[var(--op-rust)] file:bg-transparent file:px-4 file:py-1.5 file:text-sm file:font-semibold file:text-[var(--op-rust)]"
          />
        </div>
      )}

      {headers.length > 0 && (
        <div className="flex flex-col gap-4">
          <p className="m-0 text-sm font-medium">Map columns</p>
          {FIELDS.map((field) => (
            <div key={field.key} className="grid grid-cols-1 items-center gap-2 sm:grid-cols-[220px_1fr]">
              <Label htmlFor={field.key}>
                {field.label}
                {field.required && <span className="text-destructive"> *</span>}
              </Label>
              <Select
                value={mapping[field.key] ?? NONE}
                onValueChange={(value) =>
                  setMapping((prev) => {
                    const next = { ...prev };
                    if (value === NONE) delete next[field.key];
                    else next[field.key] = value;
                    return next;
                  })
                }
              >
                <SelectTrigger id={field.key} className="w-full">
                  <SelectValue placeholder="Select a column" />
                </SelectTrigger>
                <SelectContent>
                  {!field.required && <SelectItem value={NONE}>— none —</SelectItem>}
                  {headers.map((header) => (
                    <SelectItem key={header} value={header}>
                      {header}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          ))}

          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className={`${primaryBtn} min-h-10 pl-[22px]`} onClick={onUpload} disabled={loading || missingRequired.length > 0}>
              {loading ? "Uploading…" : "Upload contacts"}
            </button>
            {missingRequired.length > 0 && <p className="m-0 text-sm text-[var(--op-muted)]">Map required fields: {missingRequired.join(", ")}</p>}
          </div>
        </div>
      )}

      {error && <p className="m-0 text-sm text-destructive">{error}</p>}
      {result && <p className="m-0 text-sm text-[var(--op-ok)]">{result}</p>}
    </>
  );
}

function errorMessage(status: number, detail?: string): React.ReactNode {
  if (status === 401) {
    return (
      <>
        You need to{" "}
        <Link to="/login" className="underline">
          sign in
        </Link>{" "}
        first.
      </>
    );
  }
  return detail ?? "Upload failed";
}
