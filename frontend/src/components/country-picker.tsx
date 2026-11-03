import { ChevronDownIcon, CheckIcon, SearchIcon } from "lucide-react";
import { Popover } from "radix-ui";
import { useEffect, useRef, useState } from "react";

import { COUNTRIES, type Country } from "@/lib/countries";
import { authInput, authLabel } from "@/components/auth-layout";

// Searchable list: 238 countries is too many for a plain dropdown.
export function CountryPicker({ label, selected, onPick, show, hideDial, input = authInput }: {
  label: string;
  selected?: Country;
  onPick: (c: Country) => void;
  show: (c: Country) => React.ReactNode;
  hideDial?: boolean;
  input?: string; // trigger styling, to match the form around it
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLUListElement>(null);

  const q = query.trim().toLowerCase().replace(/^\+/, "");
  const matches = q ? COUNTRIES.filter((c) => c.name.toLowerCase().includes(q) || c.dial.startsWith(q) || c.iso.toLowerCase() === q) : COUNTRIES;

  useEffect(() => {
    listRef.current?.children[active]?.scrollIntoView({ block: "nearest" });
  }, [active, open]);

  function onOpenChange(next: boolean) {
    setOpen(next);
    setQuery("");
    setActive(Math.max(0, selected ? COUNTRIES.indexOf(selected) : 0));
  }

  function pick(c: Country) {
    onPick(c);
    setOpen(false);
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") setActive((i) => Math.min(i + 1, matches.length - 1));
    else if (e.key === "ArrowUp") setActive((i) => Math.max(i - 1, 0));
    else if (e.key === "Enter" && matches[active]) pick(matches[active]);
    else return;
    e.preventDefault();
  }

  return (
    <div className={`${authLabel} h-full`}>
      <span className="leading-tight">{label}</span>
      <Popover.Root open={open} onOpenChange={onOpenChange}>
        <Popover.Trigger className={`${input} mt-auto flex cursor-pointer items-center justify-between gap-2 text-left`} aria-label={label}>
          <span className="truncate">{selected ? show(selected) : <span className="text-[var(--op-muted)]">Select</span>}</span>
          <ChevronDownIcon className="size-4 shrink-0 text-[var(--op-muted)]" />
        </Popover.Trigger>
        <Popover.Portal>
          <Popover.Content
            align="start"
            sideOffset={6}
            className="z-50 w-72 min-w-(--radix-popover-trigger-width) overflow-hidden rounded-xl border border-[var(--op-line-3)] bg-[var(--op-card)] text-[var(--op-ink)] shadow-[0_12px_32px_rgba(0,0,0,0.35)]"
          >
            <div className="flex items-center gap-2 border-b border-[var(--op-line-3)] px-3">
              <SearchIcon className="size-4 shrink-0 text-[var(--op-muted)]" />
              <input
                autoFocus
                value={query}
                onChange={(e) => { setQuery(e.target.value); setActive(0); }}
                onKeyDown={onKeyDown}
                placeholder="Search country or code"
                className="h-10 w-full bg-transparent text-sm outline-none placeholder:text-[var(--op-muted)]"
              />
            </div>
            <ul ref={listRef} role="listbox" className="m-0 max-h-64 list-none overflow-y-auto p-1">
              {matches.map((c, i) => (
                <li
                  key={c.iso}
                  role="option"
                  aria-selected={c === selected}
                  onMouseMove={() => setActive(i)}
                  onClick={() => pick(c)}
                  className={`flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-sm ${i === active ? "bg-[var(--op-line-3)]" : ""}`}
                >
                  <span className="flex-1 truncate">{c.name}</span>
                  {!hideDial && <span className="tabular-nums text-[var(--op-muted)]">+{c.dial}</span>}
                  <CheckIcon className={`size-4 shrink-0 text-[#E8A57E] ${c === selected ? "" : "invisible"}`} />
                </li>
              ))}
              {!matches.length && <li className="px-2.5 py-2 text-sm text-[var(--op-muted)]">No matches</li>}
            </ul>
          </Popover.Content>
        </Popover.Portal>
      </Popover.Root>
    </div>
  );
}
