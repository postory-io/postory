"use client"

import { MessageSquare } from "lucide-react"
import { useIntl } from "react-intl"
import { Textarea } from "@/components/ui/textarea"
import { PartDelayControl } from "@/components/post/PartDelayControl"
import { PartCard, PartConnector, PartCounter, PartFormatTools, PartRemoveButton } from "@/components/post/PartCard"
import { strictestTextLimit } from "@/components/post/sessionPostLimits"
import { networkName, type CapabilityGate } from "@/lib/capabilities"
import type { ConnectorResponse } from "@/types/connector"

interface FirstCommentFieldProps {
  value: string
  onChange: (value: string) => void
  delaySeconds: number | null
  onDelayChange: (seconds: number | null) => void
  /** The accounts the post goes to: the comment is counted against the strictest. */
  connectors: ConnectorResponse[]
  disabled?: boolean
  /** Which accounts take a first comment (`useCapability(…, "first_comment")`):
   *  the ones that don't are named, and with none taking it the reason shows. */
  gate?: CapabilityGate<ConnectorResponse>
  /** Cleared while being edited, the card stays until it is removed (the pane's line to it too). */
  kept: boolean
  onKeptChange: (kept: boolean) => void
}

/** The card's top line: what it is. */
export function CommentCardLabel() {
  const { formatMessage } = useIntl()
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
      <MessageSquare className="size-3.5" aria-hidden="true" />
      {formatMessage({ id: "composer.first_comment.card_title", defaultMessage: "Comment on post 1" })}
    </span>
  )
}

/**
 * A post's first comment: kept in `first_comment` — from an
 * older post, the API or an AI app — and shown as the last card under the
 * parts, a reply to part 1 that every account whose network takes one sends
 * after the thread, with its own wait. New comments are parts ("Add comment",
 * "Add post") — except on All channels with a network that posts one part,
 * where the add opens this card (`ComposerEditorPane`); emptied and removed,
 * the card goes. An account may have its own in its settings block.
 */
export function FirstCommentField({
  value, onChange, delaySeconds, onDelayChange, connectors, disabled, gate, kept, onKeptChange,
}: FirstCommentFieldProps) {
  const { formatMessage, formatList } = useIntl()
  const refused = new Set((gate?.affected ?? []).map((connector) => connector.id))
  const chain = connectors.filter((connector) => !refused.has(connector.id))
  const measure = strictestTextLimit(chain, [value])
  const over = measure !== null && measure.count > measure.limit

  if (!value && !kept) return null

  return (
    <div className="relative mt-3 pl-6" data-testid="first-comment">
      <PartConnector last />
      <PartCard
        header={<CommentCardLabel />}
        tools={<PartFormatTools disabled={disabled} shortcuts />}
        counter={<PartCounter text={value} connectors={chain} />}
        rail={(
          <>
            <PartRemoveButton
              label={formatMessage({ id: "composer.first_comment.remove", defaultMessage: "Remove the first comment" })}
              confirmTitle={formatMessage({ id: "composer.first_comment.remove_title", defaultMessage: "Remove the comment?" })}
              confirmNote={formatMessage({ id: "composer.first_comment.remove_note", defaultMessage: "Its text goes too." })}
              hasContent={value.trim().length > 0}
              disabled={disabled}
              testId="first-comment-remove"
              onRemove={() => {
                onChange("")
                onDelayChange(null)
                onKeptChange(false)
              }}
            />
            <PartDelayControl
              variant="rail"
              value={delaySeconds}
              onChange={onDelayChange}
              disabled={disabled}
              label={formatMessage({ id: "composer.first_comment.delay_target", defaultMessage: "the first comment" })}
            />
          </>
        )}
      >
        <Textarea
          value={value}
          onChange={(e) => {
            onKeptChange(true)
            onChange(e.target.value)
          }}
          disabled={disabled}
          aria-invalid={over || undefined}
          data-testid="first-comment-input"
          // Opened empty by the add button: the cursor goes in.
          autoFocus={!value}
          aria-label={formatMessage({ id: "composer.first_comment.card_title", defaultMessage: "Comment on post 1" })}
          placeholder={formatMessage({ id: "composer.first_comment.placeholder", defaultMessage: "A reply to your first post — a link, a source, a call to action…" })}
          className="min-h-12 field-sizing-content resize-none border-0 bg-transparent p-0 text-md md:text-md leading-relaxed shadow-none focus-visible:ring-0 dark:bg-transparent"
        />
      </PartCard>
      {gate && !gate.allowed && gate.reason ? (
        <p role="alert" data-testid="first-comment-refused" className="mt-1.5 text-xs text-block-text">
          {formatMessage(
            { id: "composer.first_comment.refused", defaultMessage: "{reason}. Remove it to save." },
            { reason: gate.reason },
          )}
        </p>
      ) : gate?.partial ? (
        <p data-testid="first-comment-partial" className="mt-1.5 text-xs text-muted-foreground">
          {formatMessage(
            { id: "composer.first_comment.partial", defaultMessage: "{networks} won't get the first comment." },
            { networks: formatList([...new Set(gate.affected.map((connector) => networkName(connector.platform)))], { type: "conjunction" }) },
          )}
        </p>
      ) : null}
    </div>
  )
}
