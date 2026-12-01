import { useState } from "react";
import { Popover } from "radix-ui";
import { ClockIcon } from "lucide-react";

import { cn } from "@/lib/utils";

const SIZE = 208;
const RADIUS = 80;
const pad = (n: number) => String(n).padStart(2, "0");
const point = (deg: number, radius: number) => ({
  x: SIZE / 2 + radius * Math.sin((deg * Math.PI) / 180),
  y: SIZE / 2 - radius * Math.cos((deg * Math.PI) / 180),
});

/** Clock-face time picker. `value` is "HH:mm" (24h); drag the hand or tap the face; minutes are 1 apart. */
export function ClockTimePicker({ value, onChange, className }: { value: string; onChange: (v: string) => void; className?: string }) {
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState<"hour" | "minute">("hour");
  const [hour24, minute] = (value || "09:00").split(":").map(Number);
  const hour = hour24 % 12 || 12;
  const pm = hour24 >= 12;
  const set = (h24: number, m: number) => onChange(`${pad(h24)}:${pad(m)}`);

  const handDeg = step === "hour" ? (hour % 12) * 30 : minute * 6;
  const tip = point(handDeg, RADIUS);
  const marks = Array.from({ length: 12 }, (_, i) => (step === "hour" ? (i === 0 ? 12 : i) : i * 5));

  function pick(e: React.PointerEvent<HTMLDivElement>) {
    const r = e.currentTarget.getBoundingClientRect();
    const deg = (Math.atan2(e.clientX - r.left - r.width / 2, -(e.clientY - r.top - r.height / 2)) * 180) / Math.PI;
    const turn = (deg + 360) % 360;
    if (step === "hour") set((Math.round(turn / 30) % 12) + (pm ? 12 : 0), minute);
    else set(hour24, Math.round(turn / 6) % 60);
  }
  const release = () => (step === "hour" ? setStep("minute") : setOpen(false));
  function nudge(e: React.KeyboardEvent) {
    const d = e.key === "ArrowUp" || e.key === "ArrowRight" ? 1 : e.key === "ArrowDown" || e.key === "ArrowLeft" ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    if (step === "hour") set(((hour24 + d + 24) % 12) + (pm ? 12 : 0), minute);
    else set(hour24, (minute + d + 60) % 60);
  }

  return (
    <Popover.Root open={open} onOpenChange={(o) => { setOpen(o); if (o) setStep("hour"); }}>
      <Popover.Trigger
        aria-label="Time to send"
        className={cn("flex h-8 w-36 items-center justify-between gap-2 rounded-lg border border-input bg-transparent px-2.5 text-sm outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 dark:bg-input/30", className)}
      >
        <span>{hour}:{pad(minute)} {pm ? "PM" : "AM"}</span>
        <ClockIcon className="size-4 text-muted-foreground" />
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content align="start" sideOffset={6} className="z-50 w-64 rounded-xl bg-popover p-4 text-popover-foreground shadow-md ring-1 ring-foreground/10 data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95">
          <div className="mb-3 flex items-center justify-between">
            <div className="flex items-baseline text-3xl font-semibold tabular-nums">
              <button type="button" onClick={() => setStep("hour")} className={cn("rounded-md px-1.5", step === "hour" ? "bg-primary/15 text-primary" : "text-muted-foreground")}>{pad(hour)}</button>
              <span className="text-muted-foreground">:</span>
              <button type="button" onClick={() => setStep("minute")} className={cn("rounded-md px-1.5", step === "minute" ? "bg-primary/15 text-primary" : "text-muted-foreground")}>{pad(minute)}</button>
            </div>
            <div className="flex flex-col overflow-hidden rounded-lg ring-1 ring-foreground/10">
              {["AM", "PM"].map((half) => (
                <button
                  key={half}
                  type="button"
                  onClick={() => set((hour24 % 12) + (half === "PM" ? 12 : 0), minute)}
                  className={cn("px-2.5 py-1 text-xs font-semibold", (half === "PM") === pm ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted")}
                >
                  {half}
                </button>
              ))}
            </div>
          </div>
          <div
            role="slider"
            tabIndex={0}
            aria-label={step === "hour" ? "Hour" : "Minute"}
            aria-valuemin={step === "hour" ? 1 : 0}
            aria-valuemax={step === "hour" ? 12 : 59}
            aria-valuenow={step === "hour" ? hour : minute}
            onKeyDown={nudge}
            onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); pick(e); }}
            onPointerMove={(e) => { if (e.currentTarget.hasPointerCapture(e.pointerId)) pick(e); }}
            onPointerUp={release}
            className="relative mx-auto cursor-pointer touch-none select-none rounded-full bg-muted/60 outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
            style={{ width: SIZE, height: SIZE }}
          >
            <svg className="pointer-events-none absolute inset-0" width={SIZE} height={SIZE}>
              <line x1={SIZE / 2} y1={SIZE / 2} x2={tip.x} y2={tip.y} className="stroke-primary" strokeWidth={2} />
              <circle cx={SIZE / 2} cy={SIZE / 2} r={3} className="fill-primary" />
            </svg>
            {marks.map((m, i) => {
              const p = point(i * 30, RADIUS);
              return (
                <span key={m} style={{ left: p.x - 16, top: p.y - 16 }} className="pointer-events-none absolute flex size-8 items-center justify-center text-sm tabular-nums">
                  {step === "minute" ? pad(m) : m}
                </span>
              );
            })}
            <span
              style={{ left: tip.x - 16, top: tip.y - 16 }}
              className="pointer-events-none absolute flex size-8 items-center justify-center rounded-full bg-primary text-sm font-semibold tabular-nums text-primary-foreground shadow-md"
            >
              {step === "hour" ? hour : pad(minute)}
            </span>
          </div>
          <p className="mb-0 mt-3 text-center text-xs text-muted-foreground">
            {step === "hour" ? "Drag or tap to set the hour" : "Drag or tap to set the minutes"}
          </p>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
