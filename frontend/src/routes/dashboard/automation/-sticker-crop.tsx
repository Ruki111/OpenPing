// Square crop for a sticker: WhatsApp shows stickers as 512 × 512 squares. People drag and zoom any
// image into the square; the parts outside it are cut, and empty parts stay transparent. The result
// goes up as a 512 × 512 PNG, which the API turns into a WebP under WhatsApp's 100 KB limit.
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react"

const BOX = 240 // preview size in CSS pixels
const OUT = 512 // WhatsApp's sticker size

/** True for files the editor shouldn't touch: animations (kept animated by the API). */
export async function isAnimated(file: File): Promise<boolean> {
  const head = new Uint8Array(await file.slice(0, 64).arrayBuffer())
  const all = new TextDecoder("latin1").decode(head)
  const text = (from: number, to: number) => all.slice(from, to)
  if (text(0, 3) === "GIF") return true
  if (text(0, 4) === "RIFF" && text(8, 12) === "WEBP") return text(12, 16) === "VP8X" && (head[20] & 0x02) !== 0
  if (head[0] === 0x89 && text(1, 4) === "PNG") return isAnimatedPng(file)
  return false
}

/** An animated PNG has an acTL chunk before its first IDAT. Walks the chunks (length, type, data,
 *  CRC) rather than searching the bytes, so text inside a chunk can't be mistaken for one. */
async function isAnimatedPng(file: File): Promise<boolean> {
  let at = 8 // after the signature
  while (at + 8 <= file.size) {
    const header = new DataView(await file.slice(at, at + 8).arrayBuffer())
    const type = String.fromCharCode(header.getUint8(4), header.getUint8(5), header.getUint8(6), header.getUint8(7))
    if (type === "acTL") return true
    if (type === "IDAT" || type === "IEND") return false
    at += 12 + header.getUint32(0) // length + type + data + CRC
  }
  return false
}

type View = { zoom: number; x: number; y: number }

export function StickerCrop({ file, onDone, onCancel }: {
  file: File
  /** The cropped PNG, or null when the browser can't show this image (the API then fits it). */
  onDone: (png: File | null) => void
  onCancel: () => void
}) {
  const [image, setImage] = useState<HTMLImageElement | null>(null)
  const [view, setView] = useState<View>({ zoom: 1, x: 0, y: 0 })
  const canvas = useRef<HTMLCanvasElement>(null)
  const drag = useRef<{ x: number; y: number; view: View } | null>(null)
  // False once the editor closes, so a PNG still being made doesn't upload after Cancel.
  const active = useRef(true)
  useEffect(() => {
    active.current = true
    return () => {
      active.current = false
    }
  }, [])

  useEffect(() => {
    const url = URL.createObjectURL(file)
    const img = new Image()
    img.onload = () => setImage(img)
    // HEIC and some other types don't open in most browsers: upload as is, the API fits it.
    img.onerror = () => active.current && onDone(null)
    img.src = url
    return () => {
      img.onload = img.onerror = null
      URL.revokeObjectURL(url)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per file
  }, [file])

  // zoom 1 shows the whole image inside the square ("Fit"); "Fill" covers the square.
  const fit = image ? BOX / Math.max(image.naturalWidth, image.naturalHeight) : 1
  const fill = image ? Math.max(image.naturalWidth, image.naturalHeight) / Math.min(image.naturalWidth, image.naturalHeight) : 1
  const maxZoom = Math.max(fill * 3, 4)

  const draw = (target: HTMLCanvasElement, size: number) => {
    if (!image) return
    const ctx = target.getContext("2d")
    if (!ctx) return
    const k = size / BOX
    const scale = fit * view.zoom * k
    const w = image.naturalWidth * scale
    const h = image.naturalHeight * scale
    ctx.clearRect(0, 0, size, size)
    ctx.imageSmoothingQuality = "high"
    ctx.drawImage(image, size / 2 + view.x * k - w / 2, size / 2 + view.y * k - h / 2, w, h)
  }

  useEffect(() => {
    const c = canvas.current
    if (!c) return
    const ratio = window.devicePixelRatio || 1
    c.width = c.height = Math.round(BOX * ratio)
    draw(c, c.width)
  })

  const zoomTo = (zoom: number) => setView((v) => ({ ...v, zoom: Math.min(maxZoom, Math.max(0.2, zoom)) }))

  // Scrolling over the square zooms instead of scrolling the panel (React's wheel listener is passive).
  useEffect(() => {
    const c = canvas.current
    if (!c) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      setView((v) => ({ ...v, zoom: Math.min(maxZoom, Math.max(0.2, v.zoom * (e.deltaY < 0 ? 1.08 : 1 / 1.08))) }))
    }
    c.addEventListener("wheel", onWheel, { passive: false })
    return () => c.removeEventListener("wheel", onWheel)
  }, [maxZoom])

  const onPointerDown = (e: ReactPointerEvent) => {
    e.currentTarget.setPointerCapture(e.pointerId)
    drag.current = { x: e.clientX, y: e.clientY, view }
  }
  const onPointerMove = (e: ReactPointerEvent) => {
    const d = drag.current
    if (d) setView({ ...d.view, x: d.view.x + e.clientX - d.x, y: d.view.y + e.clientY - d.y })
  }

  const cancel = () => {
    active.current = false
    onCancel()
  }

  const finish = () => {
    const out = document.createElement("canvas")
    out.width = out.height = OUT
    draw(out, OUT)
    out.toBlob((blob) => {
      if (!active.current) return
      if (!blob) return onDone(null)
      const stem = file.name.replace(/\.[^.]+$/, "") || "sticker"
      onDone(new File([blob], `${stem}.png`, { type: "image/png" }))
    }, "image/png")
  }

  const preset = "cursor-pointer rounded-full border-0 px-3 py-1 text-xs font-semibold"
  return (
    <div className="flex flex-col items-center gap-3 rounded-2xl p-3 shadow-[inset_0_0_0_1px_var(--op-line-4)]">
      <div className="self-stretch text-[13px] font-semibold text-[var(--op-ink)]">Place your sticker</div>
      <canvas
        ref={canvas}
        aria-label="Sticker preview. Drag to move the image, scroll to zoom."
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={() => (drag.current = null)}
        onPointerCancel={() => (drag.current = null)}
        className="cursor-grab touch-none rounded-xl active:cursor-grabbing"
        style={{
          width: BOX,
          height: BOX,
          // A checkerboard shows which parts will be transparent.
          background: "repeating-conic-gradient(#E9E7E2 0 25%, #FFFFFF 0 50%) 0 0 / 16px 16px",
          boxShadow: "inset 0 0 0 1px var(--op-line)",
        }}
      />
      <div className="flex w-full items-center gap-2">
        <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted)" strokeWidth="2" strokeLinecap="round"><circle cx="11" cy="11" r="7" /><path d="m20 20-4-4M8 11h6" /></svg>
        <input
          type="range"
          aria-label="Zoom"
          min={0.2}
          max={maxZoom}
          step={0.01}
          value={view.zoom}
          onChange={(e) => zoomTo(Number(e.target.value))}
          className="flex-1 accent-[#E2560F]"
        />
        <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted)" strokeWidth="2" strokeLinecap="round"><circle cx="11" cy="11" r="7" /><path d="m20 20-4-4M8 11h6M11 8v6" /></svg>
      </div>
      <div className="flex gap-1.5">
        <button type="button" onClick={() => setView({ zoom: 1, x: 0, y: 0 })} className={`${preset} bg-[var(--op-chip)] text-[var(--op-ink-2)]`}>Fit whole image</button>
        <button type="button" onClick={() => setView({ zoom: fill, x: 0, y: 0 })} className={`${preset} bg-[var(--op-chip)] text-[var(--op-ink-2)]`}>Fill the square</button>
      </div>
      <div className="flex w-full gap-2">
        <button type="button" onClick={cancel} className={`${preset} flex-1 bg-[var(--op-card)] py-2 text-[var(--op-ink)] shadow-[inset_0_0_0_1px_var(--op-line)]`}>Cancel</button>
        <button type="button" disabled={!image} onClick={finish} className={`${preset} flex-1 bg-[#E2560F] py-2 text-white disabled:opacity-50`}>Use this sticker</button>
      </div>
    </div>
  )
}
