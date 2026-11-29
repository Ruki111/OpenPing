import { useState, type CSSProperties, type PointerEvent as ReactPointerEvent } from "react";

const MIN = 340;
const MAX = 760;
const clamp = (w: number) => Math.min(MAX, Math.max(MIN, w));

/** A preview column the user can drag wider, to the left. Spread `gridStyle` on the grid
 * (`lg:grid-cols-[1fr_var(--preview-w)]`) and render `handle` as the first child of the sticky aside. */
export function usePreviewWidth() {
  const [width, setWidth] = useState(MIN);

  function drag(e: ReactPointerEvent<HTMLDivElement>) {
    const startX = e.clientX;
    const startWidth = width;
    e.currentTarget.setPointerCapture(e.pointerId);
    const move = (ev: PointerEvent) => setWidth(clamp(startWidth + startX - ev.clientX));
    const stop = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
  }

  const handle = (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize the preview"
      aria-valuemin={MIN}
      aria-valuemax={MAX}
      aria-valuenow={width}
      tabIndex={0}
      onPointerDown={drag}
      onDoubleClick={() => setWidth(MIN)}
      onKeyDown={(e) => {
        if (e.key === "ArrowLeft") setWidth((w) => clamp(w + 24));
        if (e.key === "ArrowRight") setWidth((w) => clamp(w - 24));
      }}
      className="absolute -left-3 top-0 hidden h-full w-2 cursor-col-resize touch-none rounded-full hover:bg-[var(--op-line)] focus-visible:bg-[var(--op-line)] lg:block"
    />
  );

  return { gridStyle: { "--preview-w": `${width}px` } as CSSProperties, handle };
}
