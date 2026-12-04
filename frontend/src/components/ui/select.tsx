import * as React from "react"
import { Select as SelectPrimitive } from "radix-ui"
import { CheckIcon, ChevronDownIcon, ChevronUpIcon, ChevronsUpDownIcon } from "lucide-react"

import { cn } from "@/lib/utils"

// Select primitives in a pop-up button style, after Apple's Human Interface Guidelines:
// the button shows the current choice and an up/down chevron, the menu floats on a
// soft material with the check mark in front of the chosen row, and every row is
// reachable by keyboard and type-ahead. Most screens should use <Dropdown> instead.

function Select({ ...props }: React.ComponentProps<typeof SelectPrimitive.Root>) {
  return <SelectPrimitive.Root data-slot="select" {...props} />
}

function SelectGroup({ className, ...props }: React.ComponentProps<typeof SelectPrimitive.Group>) {
  return <SelectPrimitive.Group data-slot="select-group" className={cn("scroll-my-1", className)} {...props} />
}

function SelectValue({ ...props }: React.ComponentProps<typeof SelectPrimitive.Value>) {
  return <SelectPrimitive.Value data-slot="select-value" {...props} />
}

const triggerBase =
  "group/select flex min-w-0 cursor-pointer items-center justify-between gap-2 text-left whitespace-nowrap text-[var(--op-ink)] outline-none select-none transition-[background-color,box-shadow,border-color] duration-150 " +
  "focus-visible:shadow-[0_0_0_1px_#E8A57E,0_0_0_4px_rgba(226,86,15,0.14)] disabled:cursor-not-allowed disabled:opacity-50 " +
  "data-[placeholder]:text-[var(--op-muted)] aria-invalid:shadow-[0_0_0_1px_var(--op-bad-line)] " +
  "*:data-[slot=select-value]:min-w-0 *:data-[slot=select-value]:truncate [&_svg]:pointer-events-none [&_svg]:shrink-0"

const triggerLook = {
  /** Warm filled well, as used by the flow builder and settings sheets. */
  filled:
    "rounded-xl border-0 bg-[var(--op-field)] shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)] hover:bg-[var(--op-field-hover)] data-[state=open]:bg-[var(--op-field-hover)]",
  /** Hairline border on the card colour, as used by the template and campaign forms. */
  outline:
    "rounded-lg border border-input bg-transparent hover:border-[var(--op-muted-2)] data-[state=open]:border-[#E8A57E] dark:bg-input/30",
  /** Small rounded pill for toolbars, such as a sort control. */
  pill: "rounded-full border-0 bg-[var(--op-field)] font-medium hover:bg-[var(--op-field-hover)] data-[state=open]:bg-[var(--op-field-hover)]",
} as const

const triggerSize = {
  /** Toolbar controls. */
  sm: "min-h-7 px-2.5 text-xs",
  /** Matches the shared Input, as in the template and campaign forms. */
  md: "min-h-8 px-2.5 text-sm max-sm:text-base",
  /** Matches the taller fields in the flow builder and settings sheets. */
  lg: "min-h-10 px-3 text-[13px] max-sm:text-base",
} as const

export type SelectLook = keyof typeof triggerLook
export type SelectSize = keyof typeof triggerSize

function SelectTrigger({
  className,
  look = "outline",
  size = "md",
  children,
  ...props
}: React.ComponentProps<typeof SelectPrimitive.Trigger> & { look?: SelectLook; size?: SelectSize }) {
  return (
    <SelectPrimitive.Trigger
      data-slot="select-trigger"
      data-size={size}
      className={cn(triggerBase, triggerLook[look], triggerSize[size], className)}
      {...props}
    >
      {children}
      <SelectPrimitive.Icon asChild>
        <ChevronsUpDownIcon
          aria-hidden
          className={cn(
            "text-[var(--op-muted)] transition-colors group-hover/select:text-[var(--op-ink-3)]",
            size === "sm" ? "size-3.5 -mr-0.5" : "size-4 -mr-0.5",
          )}
        />
      </SelectPrimitive.Icon>
    </SelectPrimitive.Trigger>
  )
}

function SelectContent({
  className,
  children,
  position = "popper",
  align = "start",
  sideOffset = 6,
  ...props
}: React.ComponentProps<typeof SelectPrimitive.Content>) {
  return (
    <SelectPrimitive.Portal>
      <SelectPrimitive.Content
        data-slot="select-content"
        position={position}
        align={align}
        sideOffset={position === "popper" ? sideOffset : undefined}
        collisionPadding={12}
        className={cn(
          "relative z-50 overflow-hidden rounded-2xl border border-[var(--op-line-3)]/70 bg-[var(--op-card)]/95 text-[var(--op-ink)] backdrop-blur-xl backdrop-saturate-150",
          "shadow-[0_1px_2px_rgba(0,0,0,0.06),0_12px_32px_-4px_rgba(0,0,0,0.18)] dark:shadow-[0_1px_2px_rgba(0,0,0,0.4),0_16px_40px_-4px_rgba(0,0,0,0.55)]",
          "origin-(--radix-select-content-transform-origin) duration-150 ease-out data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95",
          "data-[side=bottom]:slide-in-from-top-1 data-[side=top]:slide-in-from-bottom-1 motion-reduce:animate-none",
          position === "popper" &&
            "max-h-[min(var(--radix-select-content-available-height),22rem)] min-w-(--radix-select-trigger-width) max-w-[min(28rem,calc(100vw-24px))]",
          className,
        )}
        {...props}
      >
        <SelectScrollUpButton />
        <SelectPrimitive.Viewport data-slot="select-viewport" className="p-1.5">
          {children}
        </SelectPrimitive.Viewport>
        <SelectScrollDownButton />
      </SelectPrimitive.Content>
    </SelectPrimitive.Portal>
  )
}

function SelectLabel({ className, ...props }: React.ComponentProps<typeof SelectPrimitive.Label>) {
  return (
    <SelectPrimitive.Label
      data-slot="select-label"
      className={cn("px-2.5 pt-2 pb-1 text-[11px] font-semibold tracking-wide text-[var(--op-muted)] uppercase", className)}
      {...props}
    />
  )
}

function SelectItem({
  className,
  children,
  hint,
  ...props
}: React.ComponentProps<typeof SelectPrimitive.Item> & { hint?: React.ReactNode }) {
  return (
    <SelectPrimitive.Item
      data-slot="select-item"
      className={cn(
        "relative flex w-full cursor-pointer items-start gap-2 rounded-[10px] py-2 pr-3 pl-8 text-[13px] leading-snug outline-hidden select-none",
        "data-[highlighted]:bg-[var(--op-peach)] data-[highlighted]:text-[var(--op-ink)] data-[state=checked]:font-medium",
        "data-[disabled]:cursor-not-allowed data-[disabled]:opacity-45 [&_svg]:pointer-events-none [&_svg]:shrink-0",
        className,
      )}
      {...props}
    >
      <span className="absolute top-2 left-2.5 flex size-4 items-center justify-center text-[#C2410C] dark:text-[#E8A57E]">
        <SelectPrimitive.ItemIndicator>
          <CheckIcon className="size-3.5" strokeWidth={2.75} />
        </SelectPrimitive.ItemIndicator>
      </span>
      <span className="flex min-w-0 flex-1 flex-col">
        <SelectPrimitive.ItemText>{children}</SelectPrimitive.ItemText>
        {hint && <span className="text-[11px] leading-snug font-normal text-[var(--op-muted)]">{hint}</span>}
      </span>
    </SelectPrimitive.Item>
  )
}

function SelectSeparator({ className, ...props }: React.ComponentProps<typeof SelectPrimitive.Separator>) {
  return (
    <SelectPrimitive.Separator
      data-slot="select-separator"
      className={cn("pointer-events-none mx-2 my-1 h-px bg-[var(--op-line-3)]", className)}
      {...props}
    />
  )
}

const scrollButton = "z-10 flex h-6 cursor-default items-center justify-center text-[var(--op-muted)]"

function SelectScrollUpButton({ className, ...props }: React.ComponentProps<typeof SelectPrimitive.ScrollUpButton>) {
  return (
    <SelectPrimitive.ScrollUpButton data-slot="select-scroll-up-button" className={cn(scrollButton, className)} {...props}>
      <ChevronUpIcon className="size-4" />
    </SelectPrimitive.ScrollUpButton>
  )
}

function SelectScrollDownButton({ className, ...props }: React.ComponentProps<typeof SelectPrimitive.ScrollDownButton>) {
  return (
    <SelectPrimitive.ScrollDownButton data-slot="select-scroll-down-button" className={cn(scrollButton, className)} {...props}>
      <ChevronDownIcon className="size-4" />
    </SelectPrimitive.ScrollDownButton>
  )
}

export {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectScrollDownButton,
  SelectScrollUpButton,
  SelectSeparator,
  SelectTrigger,
  SelectValue,
}
