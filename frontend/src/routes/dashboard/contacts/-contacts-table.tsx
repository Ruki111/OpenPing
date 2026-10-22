import { useEffect, useState } from "react";
import {
  ColumnDef,
  PaginationState,
  SortingState,
  flexRender,
  getCoreRowModel,
  useReactTable,
} from "@tanstack/react-table";
import { ArrowUpDown } from "lucide-react";
import { toast } from "sonner";

import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

type Contact = {
  id: number;
  name: string;
  phone: { country_code: string; number: string };
  instagram_username: string | null;
  facebook_user_id: string | null;
  opted_out: boolean;
  /* Stopped marketing in WhatsApp: marketing sends skip them, other messages still go. */
  marketing_stopped: boolean;
};

/* Manual opt-out uses the same phone-wide flag as STOP replies, covering every list. */
function OptOutToggle({ contact }: { contact: Contact }) {
  const [optedOut, setOptedOut] = useState(contact.opted_out);
  const [busy, setBusy] = useState(false);

  async function toggle() {
    setBusy(true);
    try {
      const res = await fetch(`${API}/contacts/${contact.id}/opt-out`, {
        method: optedOut ? "DELETE" : "PUT",
        credentials: "include",
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) toast.error(formatError(data.detail, "Could not update opt-out"));
      else setOptedOut(data.opted_out);
    } catch {
      toast.error("Could not reach the server");
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="flex items-center gap-2">
      <span className={optedOut ? "text-muted-foreground" : ""}>
        {optedOut ? "Opted out" : "Subscribed"}
      </span>
      {contact.marketing_stopped && !optedOut ? (
        <Badge
          variant="outline"
          className="text-xs"
          title="They stopped marketing messages in WhatsApp. Marketing broadcasts skip them; utility messages and inbox replies still go. Only they can resume marketing."
        >
          no marketing
        </Badge>
      ) : null}
      <Button variant="ghost" size="sm" onClick={toggle} disabled={busy}>
        {optedOut ? "Opt back in" : "Opt out"}
      </Button>
    </span>
  );
}

const columns: ColumnDef<Contact>[] = [
  {
    accessorKey: "name",
    header: ({ column }) => (
      <Button
        variant="ghost"
        className="px-0 hover:bg-transparent"
        onClick={() => column.toggleSorting(column.getIsSorted() === "asc")}
      >
        Name <ArrowUpDown className="ml-2 size-4" />
      </Button>
    ),
  },
  {
    id: "phone",
    header: "Phone",
    cell: ({ row }) => {
      const p = row.original.phone;
      return (
        <span className="font-mono">
          +{[p?.country_code, p?.number].filter(Boolean).join(" ")}
        </span>
      );
    },
  },
  {
    accessorKey: "instagram_username",
    header: "Instagram",
    cell: ({ getValue }) => getValue<string | null>() ?? "—",
  },
  {
    accessorKey: "facebook_user_id",
    header: "Facebook",
    cell: ({ getValue }) => getValue<string | null>() ?? "—",
  },
  {
    id: "broadcasts",
    header: "Broadcasts",
    cell: ({ row }) => <OptOutToggle key={row.original.id} contact={row.original} />,
  },
];

export function ContactsTable({ refreshKey }: { refreshKey?: number }) {
  const [data, setData] = useState<Contact[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [sorting, setSorting] = useState<SortingState>([]);
  const [pagination, setPagination] = useState<PaginationState>({
    pageIndex: 0,
    pageSize: 10,
  });
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search), 300);
    return () => clearTimeout(t);
  }, [search]);

  useEffect(() => {
    setLoading(true);
    const params = new URLSearchParams({
      limit: String(pagination.pageSize),
      offset: String(pagination.pageIndex * pagination.pageSize),
    });
    if (debouncedSearch) params.set("q", debouncedSearch);
    if (sorting[0]) {
      params.set("sort", sorting[0].id);
      params.set("order", sorting[0].desc ? "desc" : "asc");
    }
    fetch(`${API}/contacts?${params.toString()}`, { credentials: "include" })
      .then((r) => (r.ok ? r.json() : { contacts: [], total: 0 }))
      .then((d) => {
        setData(d.contacts ?? []);
        setTotal(d.total ?? 0);
      })
      .catch(() => {
        setData([]);
        setTotal(0);
      })
      .finally(() => setLoading(false));
  }, [
    pagination.pageIndex,
    pagination.pageSize,
    sorting,
    debouncedSearch,
    refreshKey,
  ]);

  const table = useReactTable({
    data,
    columns,
    pageCount: Math.max(1, Math.ceil(total / pagination.pageSize)),
    state: { sorting, pagination },
    onSortingChange: (updater) => {
      setSorting(updater);
      setPagination((p) => ({ ...p, pageIndex: 0 })); // re-sort from page 1
    },
    onPaginationChange: setPagination,
    manualPagination: true,
    manualSorting: true,
    manualFiltering: true,
    getCoreRowModel: getCoreRowModel(),
  });

  return (
    <div className="flex flex-col gap-4">
      <Input
        placeholder="Search contacts…"
        value={search}
        onChange={(e) => {
          setSearch(e.target.value);
          setPagination((p) => ({ ...p, pageIndex: 0 })); // new search → page 1
        }}
        className="max-w-xs"
      />
      <div className="border">
        <Table>
          <TableHeader>
            {table.getHeaderGroups().map((hg) => (
              <TableRow key={hg.id}>
                {hg.headers.map((h) => (
                  <TableHead key={h.id}>
                    {h.isPlaceholder
                      ? null
                      : flexRender(h.column.columnDef.header, h.getContext())}
                  </TableHead>
                ))}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {table.getRowModel().rows.length ? (
              table.getRowModel().rows.map((row) => (
                <TableRow key={row.id}>
                  {row.getVisibleCells().map((cell) => (
                    <TableCell key={cell.id}>
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell
                  colSpan={columns.length}
                  className="h-24 text-center text-muted-foreground"
                >
                  {loading ? "Loading…" : "No contacts yet."}
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>
      <div className="flex items-center justify-end gap-2">
        <span className="mr-auto text-sm text-muted-foreground">
          {total} contact(s)
        </span>
        <Button
          variant="outline"
          size="sm"
          onClick={() => table.previousPage()}
          disabled={!table.getCanPreviousPage() || loading}
        >
          Previous
        </Button>
        <span className="text-sm text-muted-foreground">
          Page {pagination.pageIndex + 1} of {table.getPageCount()}
        </span>
        <Button
          variant="outline"
          size="sm"
          onClick={() => table.nextPage()}
          disabled={!table.getCanNextPage() || loading}
        >
          Next
        </Button>
      </div>
    </div>
  );
}
