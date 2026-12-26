"use client"

import { useState } from "react"
import { Check, Copy } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { copyText } from "@/lib/copyText"
import { Hint } from "@/components/ui/tooltip"

/** Starts the local AI service (each edition's own command). */
export { START_COMMAND } from "@/edition/localAi"

/** A command that wraps only between its words, never inside one ("--build" stays whole). */
export function CommandWords({ command }: { command: string }) {
  const words = command.split(" ")
  return (
    <>
      {words.map((word, index) => (
        <span key={index}>
          <span className="whitespace-nowrap">{word}</span>
          {index < words.length - 1 ? " " : ""}
        </span>
      ))}
    </>
  )
}

/** The command, in mono so it reads exactly, with a Copy button: for a panel, a card or a dialog. */
export function CommandCopy({ command }: { command: string }) {
  const { formatMessage } = useIntl()
  const [copied, setCopied] = useState(false)
  const copyLabel = formatMessage({ id: "model_sections.copy_command", defaultMessage: "Copy command" })
  const copiedLabel = formatMessage({ id: "model_sections.copied", defaultMessage: "Command copied" })
  return (
    <div className="flex items-start gap-1 rounded-md bg-glass-chip py-1 pl-2.5 pr-1">
      <code className="min-w-0 flex-1 select-all break-words py-1 font-mono text-xs leading-[18px] text-ink"><CommandWords command={command} /></code>
      <Hint content={copied ? copiedLabel : copyLabel}>
      <button
        type="button"
        aria-label={copied ? copiedLabel : copyLabel}
        onClick={() => {
          copyText(command).then(
            () => {
              setCopied(true)
              window.setTimeout(() => setCopied(false), 1500)
            },
            () => toast.error(formatMessage({ id: "model_sections.copy_failed", defaultMessage: "Couldn't copy. Select the command and copy it." })),
          )
        }}
        className="tap-target flex size-7 shrink-0 items-center justify-center rounded-md text-dim outline-none transition-colors hover:bg-glass-hover hover:text-ink focus-visible:ring-2 focus-visible:ring-ring"
      >
        {copied ? <Check className="size-3.5 text-spot-text" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
      </button>
      </Hint>
    </div>
  )
}
