import { createFileRoute, Link } from "@tanstack/react-router";
import { useState } from "react";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { readHeaders, readRows } from "@/lib/sheet";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ContactsTable } from "./-contacts-table";

export const Route = createFileRoute("/dashboard/contacts/")({
  component: ContactsPage,
});

// Our DB fields; the user maps each to one of their sheet's headers.
const FIELDS = [
  { key: "name", label: "Name", required: true },
  { key: "phone_country_code", label: "Phone country code", required: false },
  { key: "phone_number", label: "Phone number", required: true },
  { key: "instagram_username", label: "Instagram username", required: false },
  { key: "facebook_user_id", label: "Facebook user ID", required: false },
] as const;

const NONE = "__none__"; // Radix Select can't use an empty-string value.

const normalize = (s: string) => s.trim().toLowerCase().replace(/\s+/g, "_");

// Best-effort auto-match: field key (and a few aliases) vs each header.
const ALIASES: Record<string, string[]> = {
  name: ["name"],
  phone_country_code: ["phone_country_code", "country_code", "cc"],
  phone_number: ["phone_number", "phone", "number"],
  instagram_username: ["instagram_username", "instagram", "ig"],
  facebook_user_id: ["facebook_user_id", "facebook", "fb"],
};

// The most rows the API takes in one request (api/modules/uploads/importer.py CHUNK).
const BATCH = 5000;

class HttpError extends Error {
  constructor(
    readonly status: number,
    readonly detail: unknown,
  ) {
    super(formatError(detail, "Upload failed"));
  }
}

async function post(path: string, body?: unknown) {
  // A lost connection or a server error is tried again: the API skips rows
  // it already has, so sending a batch twice is safe.
  for (let attempt = 1; ; attempt++) {
    try {
      const res = await fetch(`${API}${path}`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body ?? {}),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) return data;
      if (res.status < 500 || attempt === 3) throw new HttpError(res.status, data.detail);
    } catch (error) {
      if (error instanceof HttpError || attempt === 3) throw error;
    }
    await new Promise((resolve) => setTimeout(resolve, 2000 * attempt));
  }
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

function ContactsPage() {
  const [file, setFile] = useState<File | null>(null);
  const [headers, setHeaders] = useState<string[]>([]);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<React.ReactNode>("");
  const [result, setResult] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);

  function reset() {
    setHeaders([]);
    setMapping({});
    setResult("");
    setError("");
  }

  async function onFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const selected = e.target.files?.[0] ?? null;
    setFile(selected);
    reset();
    if (!selected) return;
    if (!/\.(csv|xlsx|xls)$/i.test(selected.name)) {
      setError("Only CSV and Excel files are allowed");
      return;
    }

    setLoading(true);
    try {
      const found = await readHeaders(selected);
      if (!found.some(Boolean)) {
        setError("The file is empty");
        return;
      }
      setHeaders(found);
      setMapping(autoGuess(found));
    } catch {
      setError("This file could not be read. Check that it is a CSV or Excel file.");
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
      // The browser reads the file; only its rows go to the API, which
      // queues them for the import worker and answers at once.
      const { upload: created } = await post("/uploads", { file_name: file.name.slice(0, 255), headers, mapping });
      let sent = 0;
      let batch = 0;
      for await (const rows of readRows(file, BATCH)) {
        await post(`/uploads/${created.id}/rows`, { batch: batch++, rows });
        sent += rows.length;
        setResult(`Sending ${file.name}… ${sent.toLocaleString()} rows. Keep this page open until it's sent.`);
      }
      let { upload } = await post(`/uploads/${created.id}/finish`, { rows_total: sent });
      // Every row is sent; the worker saves them in the background.
      while (upload.status === "IMPORTING") {
        setResult(
          `Importing ${file.name} in the background: ${upload.rows_done.toLocaleString()} of ` +
            `${sent.toLocaleString()} rows saved. You can leave this page.`,
        );
        await new Promise((resolve) => setTimeout(resolve, 2000));
        const poll = await fetch(`${API}/uploads/${created.id}`, { credentials: "include" });
        if (poll.ok) upload = (await poll.json()).upload;
      }
      if (upload.status === "FAILED") {
        setResult("");
        setError(upload.error ?? "The import failed");
        return;
      }
      setResult(
        `${upload.file_name}: ${upload.rows_done} rows, ${upload.new_contacts} new contacts, ` +
          `${upload.contacts - upload.new_contacts} already saved, ${upload.invalid_rows} without a usable number.`,
      );
      setRefreshKey((k) => k + 1); // reload the table below
    } catch (error) {
      setResult("");
      setError(
        error instanceof HttpError
          ? errorMessage(error.status, error.message)
          : "The upload stopped before every row was sent: could not reach the server. Upload the file again.",
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex flex-1 flex-col gap-4 p-4 md:gap-6 md:p-6">
      <Card>
        <CardHeader>
          <CardTitle>Upload contacts</CardTitle>
          <CardDescription>
            Upload a CSV or Excel file, then map its columns to our contact
            fields.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-6">
          <div className="flex flex-col gap-2">
            <Label htmlFor="file">File (.csv, .xlsx, .xls)</Label>
            <input
              id="file"
              type="file"
              accept=".csv,.xlsx,.xls"
              onChange={onFileChange}
              className="text-sm file:mr-4 file:rounded-md file:border file:border-input file:bg-transparent file:px-3 file:py-1.5 file:text-sm"
            />
          </div>

          {headers.length > 0 && (
            <div className="flex flex-col gap-4">
              <p className="text-sm font-medium">Map columns</p>
              {FIELDS.map((field) => (
                <div
                  key={field.key}
                  className="grid grid-cols-1 items-center gap-2 sm:grid-cols-[220px_1fr]"
                >
                  <Label htmlFor={field.key}>
                    {field.label}
                    {field.required && (
                      <span className="text-destructive"> *</span>
                    )}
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
                      {!field.required && (
                        <SelectItem value={NONE}>— none —</SelectItem>
                      )}
                      {headers.map((header) => (
                        <SelectItem key={header} value={header}>
                          {header}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              ))}

              <div className="flex items-center gap-3">
                <Button
                  onClick={onUpload}
                  disabled={loading || missingRequired.length > 0}
                >
                  {loading ? "Uploading…" : "Upload contacts"}
                </Button>
                {missingRequired.length > 0 && (
                  <p className="text-sm text-muted-foreground">
                    Map required fields: {missingRequired.join(", ")}
                  </p>
                )}
              </div>
            </div>
          )}

          {error && <p className="text-sm text-destructive">{error}</p>}
          {result && (
            <p className="text-sm text-green-600 dark:text-green-500">
              {result}
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Contacts</CardTitle>
          <CardDescription>Your uploaded contact numbers.</CardDescription>
        </CardHeader>
        <CardContent>
          <ContactsTable refreshKey={refreshKey} />
        </CardContent>
      </Card>
    </div>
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
  if (status === 403) return "You don't have permission to create contacts.";
  return detail ?? "Upload failed";
}
