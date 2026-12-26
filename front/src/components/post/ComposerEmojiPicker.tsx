"use client"

import { useState } from "react"
import { Smile } from "lucide-react"
import { EmojiPicker } from "frimousse"
import { useIntl } from "react-intl"
import { useLocale } from "@/components/i18n/useSiteText"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"

/** Our languages that the picker's emoji names (emojibase) come in; the others search in English. */
const EMOJI_LOCALES = ["en", "es", "de", "fr", "it", "pt", "nl", "pl", "uk", "ru", "vi", "th", "zh", "ja", "ko"]

/**
 * The toolbar's emoji picker (frimousse, its data in the user's language):
 * a pick goes where the user was typing — the post, a thread part or the
 * first comment — and the picker closes.
 */
export function ComposerEmojiPicker({
  onPick,
  disabled = false,
}: {
  onPick: (emoji: string) => void
  disabled?: boolean
}) {
  const intl = useIntl()
  const locale = useLocale()
  const [open, setOpen] = useState(false)
  const label = intl.formatMessage({ id: "composer.toolbar.emoji", defaultMessage: "Insert emoji" })
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <Tooltip>
        <TooltipTrigger asChild>
          <PopoverTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              disabled={disabled}
              aria-label={label}
              data-testid="composer-emoji"
              // Keep the text box's selection: the pick goes where the cursor was.
              onMouseDown={(event) => event.preventDefault()}
              className="text-muted-foreground hover:text-foreground"
            >
              <Smile className="size-4" />
            </Button>
          </PopoverTrigger>
        </TooltipTrigger>
        <TooltipContent>{label}</TooltipContent>
      </Tooltip>
      <PopoverContent
        align="start"
        side="top"
        className="w-[min(22rem,calc(100vw-2rem))] p-0"
        data-testid="composer-emoji-picker"
        onOpenAutoFocus={(event) => event.preventDefault()}
        onCloseAutoFocus={(event) => event.preventDefault()}
      >
        <EmojiPicker.Root
          locale={EMOJI_LOCALES.includes(locale) ? locale : "en"}
          columns={9}
          onEmojiSelect={({ emoji }) => {
            setOpen(false)
            onPick(emoji)
          }}
          className="isolate flex h-[min(19rem,calc(var(--radix-popover-content-available-height)-0.5rem))] w-full flex-col"
        >
          <EmojiPicker.Search
            placeholder={intl.formatMessage({ id: "composer.emoji.search", defaultMessage: "Search emoji…" })}
            className="z-10 mx-2 mt-2 appearance-none rounded-md border border-input bg-background px-2.5 py-1.5 text-sm outline-none focus:border-spot-text"
          />
          <EmojiPicker.Viewport className="relative flex-1 outline-hidden">
            <EmojiPicker.Loading className="absolute inset-0 flex items-center justify-center text-xs text-muted-foreground">
              {intl.formatMessage({ id: "composer.emoji.loading", defaultMessage: "Loading…" })}
            </EmojiPicker.Loading>
            <EmojiPicker.Empty className="absolute inset-0 flex items-center justify-center text-xs text-muted-foreground">
              {intl.formatMessage({ id: "composer.emoji.empty", defaultMessage: "No emoji found" })}
            </EmojiPicker.Empty>
            <EmojiPicker.List
              className="select-none pb-1.5"
              components={{
                CategoryHeader: ({ category, ...props }) => (
                  <div {...props} className="bg-popover px-3 pt-3 pb-1.5 text-[11px] font-medium text-muted-foreground">
                    {category.label}
                  </div>
                ),
                Row: ({ children, ...props }) => (
                  <div {...props} className="scroll-my-1.5 px-1.5">{children}</div>
                ),
                Emoji: ({ emoji, ...props }) => (
                  <button
                    {...props}
                    className="flex size-8 pointer-coarse:h-10 pointer-coarse:w-auto pointer-coarse:flex-1 pointer-coarse:text-xl items-center justify-center rounded-md text-lg data-[active]:bg-muted"
                  >
                    {emoji.emoji}
                  </button>
                ),
              }}
            />
          </EmojiPicker.Viewport>
        </EmojiPicker.Root>
      </PopoverContent>
    </Popover>
  )
}
