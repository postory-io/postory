"use client"

import { VideoPlayer } from "@/components/ui/video-player"
import { isValidElement, useContext, useRef, useState, type ComponentProps, type ReactNode } from "react"
import { Check, Copy, LinkIcon } from "lucide-react"
import { IntlContext } from "react-intl"
import remarkGfm from "remark-gfm"
import { useBuyCredits } from "@/components/billing/BillingLimitProvider"
import { buyCreditsLink } from "@/components/billing/creditShortfall"
import { useNextStep } from "@/components/billing/plans/useNextStep"
import { useCreditReturnPath } from "@/components/billing/CreditReturnScope"
import { buttonVariants } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import { classifyChatMedia } from "./chatMediaPolicy"
import { RefLink, RefMedia } from "./ChatFileMedia"
import { isMediaRef } from "./mediaRefResolver"
import { Hint } from "@/components/ui/tooltip"

/**
 * Media rendering for model-authored chat markdown.
 *
 * Every `![alt](src)` the model emits goes through `classifyChatMedia` first
 * (see `chatMediaPolicy.ts` for why). Only trusted hosts get an
 * element that fetches on its own; anything else is an inert link the user
 * must click, labelled with the hostname it would go to. The one exception is
 * a media ref (`mediaRefResolver.ts`): its link comes from the
 * user's own connector result or library, never from the model's words.
 */

/**
 * Media the model pointed somewhere we don't auto-load from. Renders the
 * destination host so the user can judge it BEFORE any request is made — the
 * whole point is that nothing leaves the browser until they click.
 */
function InertMediaLink({ href, host, alt }: { href: string; host: string; alt?: string }) {
  const intl = useContext(IntlContext)
  const unnamed = intl
    ? intl.formatMessage({ id: "chat.media.from_host", defaultMessage: "Media from {host}" }, { host })
    : `Media from ${host}`
  const label = alt?.trim() ? `${alt.trim()} — ${host}` : unnamed
  return (
    <Hint content={href}>
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer nofollow"
        data-testid="inert-chat-media"
        className={cn(
          "my-1 inline-flex max-w-full items-center gap-1.5 align-middle",
          "rounded-md border border-border bg-muted/40 px-2 py-1",
          "text-xs text-muted-foreground no-underline hover:text-foreground",
        )}
      >
        <LinkIcon className="size-3.5 shrink-0" aria-hidden />
        <span className="truncate">{label}</span>
      </a>
    </Hint>
  )
}

/**
 * Renders a markdown image, adapting to its natural size on load: small
 * help-doc glyphs (<= 64px) flow inline, vertically centered with the text at
 * ~text height so steps read like the source article ("tap [icon] Create");
 * anything larger renders as a bordered block. Small glyphs are mono line-art
 * PNGs with transparent backgrounds, so they sit on a white rounded chip —
 * otherwise their dark strokes disappear against the dark chat background.
 * Until the image loads we render it inline-small to avoid a layout jump for
 * the common (glyph) case.
 */
function AdaptiveImage({ src, alt }: { src: string; alt?: string }) {
  const [isBlock, setIsBlock] = useState(false)
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={src}
      alt={alt}
      loading="lazy"
      referrerPolicy="no-referrer"
      onLoad={(e) => {
        const img = e.currentTarget
        const big = img.naturalWidth > 64 || img.naturalHeight > 64
        if (big !== isBlock) setIsBlock(big)
      }}
      className={cn(
        isBlock
          ? "my-2 block max-w-full h-auto rounded-lg border border-border"
          : "inline align-middle mx-0.5 my-0 h-[1.45em] w-auto rounded bg-white p-0.5",
      )}
    />
  )
}

function UnavailableMedia({ alt }: { alt?: string }) {
  const intl = useContext(IntlContext)
  const text = alt
    ? intl?.formatMessage({ id: "chat.media.unavailable_named", defaultMessage: "{name} (media unavailable)" }, { name: alt }) ?? `${alt} (media unavailable)`
    : intl?.formatMessage({ id: "chat.media.unavailable", defaultMessage: "Media unavailable" }) ?? "Media unavailable"
  return <span className="text-xs text-muted-foreground" data-testid="inert-chat-media">{text}</span>
}

export function MarkdownImage({ src, alt }: { src?: string; alt?: string }) {
  if (isMediaRef(src)) return <RefMedia refId={src.trim()} alt={alt} />
  const verdict = classifyChatMedia(src)
  if (!verdict) return null

  switch (verdict.kind) {
    case "video":
      return (
        <VideoPlayer
          wrapperClassName="max-w-md"
          src={verdict.src}
          controls
          preload="metadata"
          aria-label={alt || undefined}
          className="my-2 block w-full max-w-md max-h-[28rem] rounded-lg border border-border"
        />
      )
    case "audio":
      return (
        <audio
          src={verdict.src}
          controls
          preload="metadata"
          aria-label={alt || undefined}
          className="my-2 block w-full max-w-md"
        />
      )
    case "image":
      return <AdaptiveImage src={verdict.src} alt={alt} />
    case "link":
      return <InertMediaLink href={verdict.href} host={verdict.host} alt={alt} />
    case "text":
      // Not a usable URL (data:, javascript:, garbage). No anchor — an
      // untrusted scheme must not become something clickable either.
      return <UnavailableMedia alt={alt?.trim()} />
  }
}

/**
 * Stable module-level identity for react-markdown's `components` map. Defining
 * this inline per render makes react-markdown REMOUNT every image (a new
 * component type each render), which resets the inline/block state and fires
 * DOM mutations on every keystroke.
 */
export const MarkdownImageRenderer = ({
  src,
  alt,
}: {
  src?: string | Blob
  alt?: string
}) => <MarkdownImage src={typeof src === "string" ? src : undefined} alt={alt ?? ""} />

/**
 * Stable identities for react-markdown, shared by every chat surface. These
 * MUST stay at module scope, NOT be recreated inline per render: a new
 * `components`/`remarkPlugins` object each render makes react-markdown REMOUNT
 * every `<img>`/`<VideoPlayer>`/`<a>` (a new component type), which (a) resets the
 * image's inline/block state and (b) fires DOM childList mutations on every
 * keystroke — the latter used to trigger the scroll manager's observer and
 * yank the chat up while typing.
 */
export const REMARK_PLUGINS = [remarkGfm]

/** Small enough to sit in a line of prose, over the prose's own link colour and underline. */
const BUY_BUTTON = "my-0.5 h-7 px-3 align-middle text-foreground! no-underline!"

/** `[text](url)` source links open in a new tab so the user keeps the chat. */
const MARKDOWN_LINK = ({ href, children, ...props }: ComponentProps<"a">) =>
  isMediaRef(href) ? <RefLink refId={href.trim()}>{children}</RefLink> : <WebLink href={href} {...props}>{children}</WebLink>

const WebLink = ({ href, children, ...props }: ComponentProps<"a">) => {
  const { openBuyCredits } = useBuyCredits()
  const returnPath = useCreditReturnPath()
  // The "Buy credits" link the agent's answers carry (`buy_link`, back/app/services/turn_credits.py) is a button, and
  // in a chat the checkout page can return to it opens the Buy credits dialog here with its gap, as every Buy credits
  // button of the chat does (a purchase ended in another tab would lose the request). Elsewhere, or with a
  // modifier key, it stays a link.
  const buy = buyCreditsLink(href)
  const buysHere = buy !== null && returnPath !== undefined
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer nofollow"
      {...props}
      className={
        buy ? cn(buttonVariants({ variant: "outline", size: "sm" }), BUY_BUTTON) : props.className
      }
      onClick={
        buysHere
          ? (event) => {
              if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
              event.preventDefault()
              openBuyCredits({ neededCredits: buy.neededCredits, returnPath })
            }
          : undefined
      }
    >
      {buy ? <BuyLinkLabel>{children}</BuyLinkLabel> : children}
    </a>
  )
}

/** A buy link's words are the chat's; on the free trial, which buys no pack, the button says what it does. */
function BuyLinkLabel({ children }: { children: ReactNode }) {
  const next = useNextStep()
  return <>{next.kind === "trial" ? next.label : children}</>
}

/**
 * A fenced block in an answer — a script, a prompt, a message to paste elsewhere (the agent puts such text in one,
 * "…") — with its own Copy button, the block's text exactly.
 */
function MarkdownCodeBlock({ children, node: _node, ...rest }: ComponentProps<"pre"> & { node?: unknown }) {
  const intl = useContext(IntlContext)
  const ref = useRef<HTMLPreElement>(null)
  const [copied, setCopied] = useState(false)
  const label = intl ? intl.formatMessage({ id: "chat.message.copy_text", defaultMessage: "Copy text" }) : "Copy text"
  const copy = () => {
    const text = ref.current?.textContent ?? ""
    void navigator.clipboard?.writeText(text.replace(/\n$/, ""))
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }
  return (
    <div className="not-prose group/code relative my-3">
      <pre
        ref={ref}
        {...rest}
        className="m-0 whitespace-pre-wrap break-words rounded-xl border border-line2 bg-mass text-[15px] leading-relaxed text-ink"
        // Inline: the global pre/code rules sit outside Tailwind's layers and would win over its utilities.
        style={{ padding: "0.75rem 2.75rem 0.75rem 1rem", fontFamily: "inherit" }}
      >
        {/* The block's words alone, in the answer's font: no <code> with its monospace look. */}
        {isValidElement<{ children?: ReactNode }>(children) ? children.props.children : children}
      </pre>
      <Hint content={label}>
        <button
          type="button"
          onClick={copy}
          aria-label={label}
          data-testid="chat-code-copy"
          className="tap-target absolute right-2 top-2 rounded-md p-1.5 text-faint transition-colors hover:bg-muted hover:text-spot-text"
        >
          {copied ? <Check className="size-4" /> : <Copy className="size-4" />}
        </button>
      </Hint>
    </div>
  )
}

/**
 * The map for EVERY model-authored markdown surface — agent answers, and the
 * extracted-page and web-search panels, whose content is scraped
 * from pages an attacker can host and so needs the same media policy.
 */
export const AGENT_MARKDOWN_COMPONENTS = {
  img: MarkdownImageRenderer,
  a: MARKDOWN_LINK,
  pre: MarkdownCodeBlock,
}
