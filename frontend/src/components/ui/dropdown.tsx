import * as React from "react"

import { cn } from "@/lib/utils"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  type SelectLook,
  type SelectSize,
} from "@/components/ui/select"

export type DropdownOption<T extends string = string> = {
  value: T
  label: React.ReactNode
  /** Secondary line under the label in the menu, such as a status or a reason. */
  hint?: React.ReactNode
  disabled?: boolean
}

type Props<T extends string> = {
  value: T | ""
  onChange: (value: T) => void
  options: readonly DropdownOption<T>[]
  /** Shown when nothing is chosen yet. */
  placeholder?: React.ReactNode
  /** Shown inside the menu when there are no options. */
  empty?: React.ReactNode
  look?: SelectLook
  size?: SelectSize
  /** Trigger classes, for width and layout. */
  className?: string
  menuClassName?: string
  /** Which edge of the button the menu lines up with. */
  align?: "start" | "end"
  id?: string
  disabled?: boolean
  invalid?: boolean
  "aria-label"?: string
}

/**
 * The one dropdown for the app. It replaces native <select> so every choice looks and
 * behaves the same: a pop-up button with the current value, a floating menu with a check
 * on the chosen row, a secondary hint line when a row needs one, and full keyboard and
 * type-ahead support. An empty `value` shows the placeholder.
 */
export function Dropdown<T extends string>({
  value,
  onChange,
  options,
  placeholder = "Choose…",
  empty = "Nothing to choose yet",
  look = "outline",
  size = "md",
  className,
  menuClassName,
  align = "start",
  id,
  disabled,
  invalid,
  "aria-label": ariaLabel,
}: Props<T>) {
  return (
    <Select value={value} onValueChange={(next) => onChange(next as T)} disabled={disabled}>
      <SelectTrigger id={id} look={look} size={size} aria-label={ariaLabel} aria-invalid={invalid || undefined} className={cn("w-full", className)}>
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent align={align} className={menuClassName}>
        {options.length === 0 ? (
          <div className="px-3 py-2.5 text-[13px] text-[var(--op-muted)]">{empty}</div>
        ) : (
          options.map((o) => (
            <SelectItem key={o.value} value={o.value} disabled={o.disabled} hint={o.hint}>
              {o.label}
            </SelectItem>
          ))
        )}
      </SelectContent>
    </Select>
  )
}
