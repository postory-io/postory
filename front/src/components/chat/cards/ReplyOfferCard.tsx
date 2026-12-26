"use client";

import { Loader2, Send } from "lucide-react";
import { useEffect, useId, useMemo, useState } from "react";
import { useIntl, type IntlShape } from "react-intl";

import { LimitWallButton } from "@/components/billing/plans/LimitWallButton";
import { NextStepLabel } from "@/components/billing/plans/NextStepLabel";
import { useBuyCredits } from "@/components/billing/BillingLimitProvider";
import { useCreditReturnPath } from "@/components/billing/CreditReturnScope";
import { MONO_META_CLASS, StatusDot } from "@/components/studio/chassis";
import type { StudioAccountRef } from "@/components/studio/workspace/types";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { atHandle, platformName } from "@/lib/platformNames";
import { postLength } from "@/lib/postLength";
import { cn } from "@/lib/utils";
import type { ActionCard, ReplyOfferItem, ReplySendItem } from "@/types/session";
import { cloudLines } from "@/lib/cloudLines";

const LINE = "flex w-full max-w-[88%] flex-wrap items-center gap-x-3 gap-y-1 py-1";
const TEXT = "min-w-0 truncate text-[12.5px] text-dim";
/** A comment longer than this may run past two lines: it gets a Show. */
const CLAMP_CHARS = 140;

/** "@handle (Bluesky)": the connected account when the page knows it, else the card's own label. */
export function replyChannelLabel(card: ActionCard, accounts: StudioAccountRef[]): string {
  const account = accounts.find((a) => a.id === card.connectionId);
  const platform = account?.platform ?? card.platform ?? null;
  if (account?.platform_username) return `${atHandle(account.platform_username, platform)} (${platformName(platform)})`;
  return card.account ?? platformName(platform);
}

/** A reply or refusal code in words (a card's `code`, a reply's `issue`, a failed send's `code`). */
export function replyCodeReason(code: string, intl: IntlShape, fallback?: string): string {
  switch (code) {
    case "too_long":
    case "text_too_long":
      return intl.formatMessage({ id: "studio.reply_card.code.too_long", defaultMessage: "Too long for this network" });
    case "empty":
    case "empty_text":
      return intl.formatMessage({ id: "studio.reply_card.code.empty", defaultMessage: "The reply is empty" });
    case "credit_limit":
      return intl.formatMessage({ id: "studio.reply_card.code.credit_limit", defaultMessage: "Not enough credits" });
    case "trial_limit":
      return cloudLines.replyTrialLimit?.(intl.formatMessage)
        ?? fallback ?? intl.formatMessage({ id: "studio.reply_card.code.other", defaultMessage: "Can't be sent as it is" });
    case "daily_cap":
      return intl.formatMessage({ id: "studio.reply_card.code.daily_cap", defaultMessage: "Today's limit of 50 replies is reached" });
    case "reply_target_taken":
    case "reply_already_answered":
      return intl.formatMessage({ id: "studio.reply_card.answered", defaultMessage: "Already answered" });
    case "reconnect_required":
      return intl.formatMessage({ id: "studio.reply_card.code.reconnect_required", defaultMessage: "Reconnect the channel first" });
    case "not_under_your_post":
      return intl.formatMessage({ id: "studio.reply_card.code.not_under_your_post", defaultMessage: "Not under your own post" });
    case "changed":
      return intl.formatMessage({ id: "studio.reply_card.code.changed", defaultMessage: "The comments changed — check the replies again" });
    case "offer_spent":
      return intl.formatMessage({ id: "studio.reply_card.code.offer_spent", defaultMessage: "This offer is no longer active — ask again" });
    case "offer_expired":
      return intl.formatMessage({ id: "studio.reply_card.expired", defaultMessage: "This offer expired — ask again" });
    default:
      return fallback ?? intl.formatMessage({ id: "studio.reply_card.code.other", defaultMessage: "Can't be sent as it is" });
  }
}

/** Issues the user fixes on the card (the server's `studio_replies._FIXABLE_ISSUES`): any other leaves the reply unsendable. */
const FIXABLE_ISSUES: ReadonlySet<string> = new Set(["too_long", "credit_limit"]);

/** Whether a reply can be sent from the card (the server's `studio_replies.sendable`). */
export function replySendable(reply: ReplyOfferItem): boolean {
  return !reply.answered && (!reply.issue || FIXABLE_ISSUES.has(reply.issue));
}

/** The first ticks: every sendable reply, or with the balance short only the first `covers` of them. */
function initialTicks(replies: ReplyOfferItem[], covers: number | null | undefined): Record<string, boolean> {
  let left = typeof covers === "number" ? Math.max(0, covers) : Number.POSITIVE_INFINITY;
  return Object.fromEntries(replies.map((r) => {
    const tick = replySendable(r) && left > 0;
    if (tick) left -= 1;
    return [r.replyTo, tick];
  }));
}

/** The comments in their order, those under one post together, each group once with its post. */
function groupByPost(replies: ReplyOfferItem[]): { parentId: string | null; parentPreview: string | null; items: ReplyOfferItem[] }[] {
  const groups: { parentId: string | null; parentPreview: string | null; items: ReplyOfferItem[] }[] = [];
  for (const reply of replies) {
    const group = groups.find((g) => g.parentId === reply.parentId);
    if (group) group.items.push(reply);
    else groups.push({ parentId: reply.parentId, parentPreview: reply.parentPreview, items: [reply] });
  }
  return groups;
}

export interface ReplyOfferCardProps {
  card: ActionCard;
  accounts: StudioAccountRef[];
  /** The newest reply's, and the chat is the viewer's. */
  live: boolean;
  /** Its Send was pressed and the click's turn is running. */
  sending?: boolean;
  /** Another turn or action is running: the buttons wait. */
  disabled?: boolean;
  onSend?: (card: ActionCard, replies: ReplySendItem[]) => void;
  onDismiss?: (card: ActionCard) => void;
}

/**
 * Replies to a channel's comments the agent drafted: each comment,
 * the reply in an editable field with the network's counter and a Send tick, and
 * the price and queue before the click. A typed "yes" never sends; only Send does,
 * with the ticked replies as edited. Live only on the newest reply until it expires.
 */
export function ReplyOfferCard({ card, accounts, live, sending, disabled, onSend, onDismiss }: ReplyOfferCardProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const { openBuyCredits } = useBuyCredits();
  const returnPath = useCreditReturnPath();
  const replies = useMemo(() => card.replies ?? [], [card.replies]);
  const [texts, setTexts] = useState<Record<string, string>>(() => Object.fromEntries(replies.map((r) => [r.replyTo, r.draft])));
  const [checked, setChecked] = useState<Record<string, boolean>>(() => initialTicks(replies, card.needsCredit ? card.covers : null));
  const [open, setOpen] = useState<Record<string, boolean>>({});

  const expiresAt = card.expiresAt ? Date.parse(card.expiresAt) : NaN;
  const [lapsed, setLapsed] = useState(false);
  useEffect(() => {
    if (!live || Number.isNaN(expiresAt)) return;
    // Turns to expired when the offer does, never on a stale clock read in render.
    const timer = setTimeout(() => setLapsed(true), Math.max(0, expiresAt - Date.now()));
    return () => clearTimeout(timer);
  }, [live, expiresAt]);

  const channel = replyChannelLabel(card, accounts);
  const title = formatMessage({ id: "studio.reply_card.title", defaultMessage: "Replies to comments · {channel}" }, { channel });

  if (card.dismissed || !live) {
    // Cancelled, or a later reply replaced it: one muted line.
    return (
      <div className={LINE} data-testid="reply-offer-closed">
        <span className="flex min-w-0 items-center gap-2">
          <span aria-hidden className="flex size-3 shrink-0 items-center justify-center"><StatusDot tone="idle" /></span>
          <span className={cn(TEXT, "text-faint")}>
            {[title, card.dismissed
              ? formatMessage({ id: "studio.reply_card.dismissed", defaultMessage: "cancelled" })
              : formatMessage({ id: "studio.reply_card.inactive", defaultMessage: "no longer active" })].join(" · ")}
          </span>
        </span>
      </div>
    );
  }

  const platform = accounts.find((a) => a.id === card.connectionId)?.platform ?? card.platform ?? null;
  const maxChars = card.maxChars ?? Number.POSITIVE_INFINITY;
  const perReply = card.creditsPerReply ?? 0;
  const picked = replies.filter((r) => replySendable(r) && checked[r.replyTo]);
  const lengthOf = (r: ReplyOfferItem) => postLength(platform, texts[r.replyTo] ?? "");
  const invalid = picked.some((r) => (texts[r.replyTo] ?? "").trim() === "" || lengthOf(r) > maxChars);
  const state = lapsed ? "expired" : sending ? "sending" : "offered";
  const locked = state !== "offered" || disabled;
  const canSend = !locked && !!onSend && picked.length > 0 && !invalid;
  const sendableCount = replies.filter(replySendable).length;
  const covers = card.needsCredit && typeof card.covers === "number" ? Math.min(card.covers, sendableCount) : null;
  // A fresh offer the balance is short of: a neutral note, not a refused send.
  const shortNote = !card.code && covers !== null;
  const buyCredits = card.needsCredit && (
    <Button
      type="button"
      variant="outline"
      size="sm"
      className="max-sm:h-10"
      data-testid="reply-offer-buy-credits"
      onClick={() => openBuyCredits({
        neededCredits: Math.max(1, (covers !== null ? sendableCount - covers : picked.length) * perReply),
        returnPath,
      })}
    >
      <NextStepLabel />
    </Button>
  );

  return (
    <section
      data-testid="reply-offer-card"
      aria-label={title}
      className="my-1.5 w-full max-w-[88%] rounded-xl border border-line2 bg-panel shadow-card"
    >
      <header className="border-b border-line2 px-4 py-2.5">
        <span className={cn("text-spot-text", MONO_META_CLASS)}>{title}</span>
      </header>

      {card.code && (
        <div data-testid="reply-offer-reason" className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line2 px-4 py-2.5 text-sm text-ink">
          <span className="flex min-w-0 items-start gap-2">
            <span aria-hidden className="flex h-5 shrink-0 items-center"><StatusDot tone="block" /></span>
            <span>
              {formatMessage(
                { id: "studio.reply_card.not_sent", defaultMessage: "{reason} — nothing was sent." },
                { reason: replyCodeReason(card.code, intl) },
              )}
            </span>
          </span>
          {buyCredits}
          <LimitWallButton code={card.code} className={cn(buttonVariants({ variant: "outline", size: "sm" }), "max-sm:h-10")} testId="reply-offer-start-plan" />
        </div>
      )}

      {shortNote && (
        <div data-testid="reply-offer-short" className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line2 px-4 py-2.5 text-sm text-ink">
          <span className="flex min-w-0 items-start gap-2">
            <span aria-hidden className="flex h-5 shrink-0 items-center"><StatusDot tone="wait" /></span>
            <span>
              {formatMessage(
                {
                  id: "studio.reply_card.short",
                  defaultMessage: "{covers, plural, =0 {Your balance covers none of the {total} replies.} other {Your balance covers # of {total} replies — {rest, plural, one {the other # is unticked} other {the other # are unticked}}.}}",
                },
                { covers, total: sendableCount, rest: sendableCount - (covers ?? 0) },
              )}
            </span>
          </span>
          {buyCredits}
        </div>
      )}

      <div className="divide-y divide-line2">
        {groupByPost(replies).map((group) => (
          <div key={group.parentId ?? "none"} className="px-4 py-3">
            {group.parentPreview && (
              <p translate="no" className="notranslate mb-2 truncate text-xs text-dim">
                {formatMessage({ id: "studio.reply_card.to_post", defaultMessage: "on the post: {preview}" }, { preview: group.parentPreview })}
              </p>
            )}
            <ul className="space-y-4">
              {group.items.map((reply) => (
                <ReplyRow
                  key={reply.replyTo}
                  reply={reply}
                  text={texts[reply.replyTo] ?? ""}
                  length={lengthOf(reply)}
                  maxChars={maxChars}
                  checked={replySendable(reply) && !!checked[reply.replyTo]}
                  sendable={replySendable(reply)}
                  expanded={!!open[reply.replyTo]}
                  locked={!!locked}
                  intl={intl}
                  onText={(value) => setTexts((prev) => ({ ...prev, [reply.replyTo]: value }))}
                  onChecked={(value) => setChecked((prev) => ({ ...prev, [reply.replyTo]: value }))}
                  onExpand={() => setOpen((prev) => ({ ...prev, [reply.replyTo]: true }))}
                />
              ))}
            </ul>
          </div>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-3 border-t border-line2 px-4 py-3">
        {state === "expired" ? (
          <p className="text-sm text-dim" data-testid="reply-offer-expired">
            {formatMessage({ id: "studio.reply_card.expired", defaultMessage: "This offer expired — ask again" })}
          </p>
        ) : (
          <>
            <p className="min-w-[11rem] flex-1 text-sm text-ink tabular-nums" data-testid="reply-offer-summary">
              {formatMessage(
                {
                  id: "studio.reply_card.summary",
                  defaultMessage: "{count, plural, =0 {Nothing ticked} one {Send # · goes out now} other {Send # · first now, the rest at least a minute apart}}",
                },
                { count: picked.length, credits: picked.length * perReply },
              )}
            </p>
            <div className="flex flex-wrap items-center gap-2">
              {onDismiss && (
                <Button type="button" variant="ghost" size="sm" className="max-sm:h-10" disabled={!!locked} onClick={() => onDismiss(card)}>
                  {formatMessage({ id: "studio.reply_card.cancel", defaultMessage: "Cancel" })}
                </Button>
              )}
              <Button
                type="button"
                variant="accent"
                size="sm"
                className="max-sm:h-10"
                disabled={!canSend}
                onClick={() => onSend?.(card, picked.map((r) => ({ replyTo: r.replyTo, text: (texts[r.replyTo] ?? "").trim() })))}
              >
                {state === "sending" ? <Loader2 className="size-3.5 animate-spin" /> : <Send className="size-3.5" />}
                {state === "sending"
                  ? formatMessage({ id: "studio.reply_card.sending", defaultMessage: "Sending…" })
                  : formatMessage({ id: "studio.reply_card.send", defaultMessage: "Send" })}
              </Button>
            </div>
          </>
        )}
      </div>
    </section>
  );
}

function ReplyRow({ reply, text, length, maxChars, checked, sendable, expanded, locked, intl, onText, onChecked, onExpand }: {
  reply: ReplyOfferItem;
  /** False for an issue the card cannot fix: no tick, its reason shown. */
  sendable: boolean;
  text: string;
  length: number;
  maxChars: number;
  checked: boolean;
  expanded: boolean;
  locked: boolean;
  intl: IntlShape;
  onText: (value: string) => void;
  onChecked: (value: boolean) => void;
  onExpand: () => void;
}) {
  const { formatMessage } = intl;
  const fieldId = useId();
  const over = length > maxChars;
  const long = reply.comment.length > CLAMP_CHARS || reply.comment.includes("\n");
  const author = reply.author ? `@${reply.author.replace(/^@/, "")}` : "";
  return (
    <li data-testid="reply-offer-item" className="space-y-2">
      <div className="text-sm">
        <p className="truncate text-dim">
          {reply.authorName ? <span className="font-medium text-ink">{reply.authorName} </span> : null}
          {author}
        </p>
        <p translate="no" className={cn("notranslate whitespace-pre-wrap text-ink", !expanded && "line-clamp-2")}>{reply.comment}</p>
        {long && !expanded && (
          <button type="button" onClick={onExpand} className="tap-target text-xs text-spot-text hover:underline max-sm:min-h-10">
            {formatMessage({ id: "studio.reply_card.show_more", defaultMessage: "Show" })}
          </button>
        )}
      </div>
      {reply.answered ? (
        <p className="flex items-center gap-2 text-xs text-dim" data-testid="reply-offer-answered">
          <StatusDot tone="idle" />
          {formatMessage({ id: "studio.reply_card.answered", defaultMessage: "Already answered" })}
        </p>
      ) : (
        <div className="flex items-start gap-1">
          <label className="flex size-10 shrink-0 cursor-pointer items-center justify-center">
            <Checkbox
              checked={checked}
              disabled={locked || !sendable}
              onCheckedChange={(value) => onChecked(value === true)}
              aria-label={formatMessage({ id: "studio.reply_card.tick_label", defaultMessage: "Send the reply to {author}" }, { author: author || reply.authorName || "" })}
            />
          </label>
          <div className="min-w-0 flex-1 space-y-1">
            <textarea
              id={fieldId}
              value={text}
              disabled={locked || !sendable}
              onChange={(event) => onText(event.target.value)}
              rows={2}
              aria-label={formatMessage({ id: "studio.reply_card.reply_label", defaultMessage: "Reply" })}
              aria-invalid={over || (checked && text.trim() === "") || undefined}
              className="block w-full resize-y rounded-lg border border-input bg-card px-3 py-2 text-[14px] leading-relaxed text-ink outline-none focus-visible:border-spot-text focus-visible:ring-[3px] focus-visible:ring-spot-text/15 aria-invalid:border-destructive disabled:opacity-60"
            />
            <div className="flex items-center justify-between gap-3 text-xs">
              <span className="text-block-text">{reply.issue ? replyCodeReason(reply.issue, intl) : ""}</span>
              {Number.isFinite(maxChars) && (
                <span className={cn("tabular-nums", over ? "text-block-text" : "text-faint")}>{`${length}/${maxChars}`}</span>
              )}
            </div>
          </div>
        </div>
      )}
    </li>
  );
}
