"use client";

import { CornerDownRight } from "lucide-react";
import { useIntl } from "react-intl";

import { ViaAiAppChip } from "@/components/post/ViaAiAppChip";
import { isAgentWrite } from "@/lib/provenance";
import { AccountAvatar } from "@/components/ui/account-avatar";
import { VerifiedBadge } from "@/components/ui/verified-badge";
import { atHandle } from "@/lib/platformNames";
import { cn } from "@/lib/utils";
import type { AccountDataReceivedReply } from "@/types/accountData";
import type { ThreadsPost } from "@/types/connector";

import { PostMedia } from "../ConnectorPostItem";
import { networkOf, openOnLabel, timeAgo } from "../connectorInsightsFormat";
import { PendingAnswer } from "./PendingAnswer";
import { ReplyMetricItems, visibleMetrics } from "./ReplyMetrics";
import { DATA_ACCENT_TEXT } from "./accountDataTheme";
import {
  answerDisplayText,
  parentQuoteDisplayText,
  receivedReplyDisplayText,
} from "./receivedReplyText";
import { Hint } from "@/components/ui/tooltip";

/**
 * A relative time that IS the link to the network — X's own convention, and it
 * spares every row an external-link icon. `title` gives the hover hint, and the
 * accessible name keeps the time while saying where the link goes.
 */
function TimeLink({
  href,
  iso,
  platform,
  className,
}: {
  href: string | null;
  iso: string | null;
  platform: string | null;
  className?: string;
}) {
  const intl = useIntl();
  const when = iso
    ? timeAgo(iso, intl)
    : intl.formatMessage({ id: "connectors.reply.view", defaultMessage: "View" });
  if (!href) {
    return iso ? (
      <span
        className={cn(
          "shrink-0 whitespace-nowrap text-xs text-muted-foreground",
          className,
        )}
      >
        {when}
      </span>
    ) : null;
  }
  return (
    <Hint content={openOnLabel(intl, platform)}>
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        aria-label={`${openOnLabel(intl, platform)} (${when})`}
        className={cn(
          "tap-target shrink-0 whitespace-nowrap text-xs text-muted-foreground underline-offset-2 transition-colors hover:text-foreground hover:underline",
          className,
        )}
      >
        {when}
      </a>
    </Hint>
  );
}

/**
 * The user's post (or reply) a run of rows answers — ONE small muted line, the
 * whole of it a link to the parent on its network. The list renders it once per
 * run of consecutive rows under the same parent, as the run's header.
 */
export function ReceivedParentLine({
  parent,
  platform,
  ownAvatarUrl,
  ownUsername,
}: {
  parent: AccountDataReceivedReply["in_reply_to"];
  platform: string | null;
  ownAvatarUrl: string | null;
  ownUsername: string | null;
}) {
  const intl = useIntl();
  const what =
    parent.kind === "reply"
      ? intl.formatMessage({ id: "connectors.reply.your_reply", defaultMessage: "Your reply" })
      : intl.formatMessage({ id: "connectors.reply.your_post", defaultMessage: "Your post" });
  const text = parentQuoteDisplayText(parent.text, parent.kind);
  const content = (
    <>
      <AccountAvatar
        avatarUrl={ownAvatarUrl}
        username={ownUsername}
        displayName={ownUsername}
        size={16}
        deferUntilVisible
      />
      <span className="shrink-0 font-medium">
        {what}
        {text ? ":" : ""}
      </span>
      {text && <span className="min-w-0 truncate">{text}</span>}
      {parent.posted_at && (
        <span className="shrink-0 whitespace-nowrap">
          · {timeAgo(parent.posted_at, intl)}
        </span>
      )}
    </>
  );
  const className = "mx-5 mt-3 flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground";
  return parent.permalink ? (
    <Hint content={openOnLabel(intl, platform)}>
      <a
        href={parent.permalink}
        target="_blank"
        rel="noopener noreferrer"
        data-testid="received-reply-parent"
        className={`${className} transition-colors hover:text-foreground pointer-coarse:-mb-2.5 pointer-coarse:mt-0.5 pointer-coarse:py-2.5`}
      >
        {content}
      </a>
    </Hint>
  ) : (
    <div data-testid="received-reply-parent" className={className}>
      {content}
    </div>
  );
}

export interface ReceivedReplyItemProps {
  reply: AccountDataReceivedReply;
  /** The channel's network: what its links name. */
  platform: string | null;
  /** The connected account's handle — the leading mention X adds to strip. */
  ownUsername: string | null;
}

/**
 * One reply someone else left on the user's post.
 *
 * The header is one line at every width: name (truncating), @handle from `sm`,
 * the time as the link to X, and — only when there is something to act on — an
 * "Unanswered" chip on the right. Answered needs no chip: the "Your answer"
 * block under the text says it.
 */
export function ReceivedReplyItem({ reply, platform, ownUsername }: ReceivedReplyItemProps) {
  const author = reply.author;
  const intl = useIntl();
  const name =
    author.display_name ||
    author.username ||
    intl.formatMessage({ id: "connectors.post.unknown_author", defaultMessage: "Unknown" });
  // A real handle with its network's prefix (`atHandle`); a commenter known
  // only by a name (a Facebook author) shows it once, as the name, never "@Olena K".
  const prefixed = author.username ? atHandle(author.username, platform) : null;
  const handle = prefixed && prefixed !== name ? prefixed : null;
  const text = receivedReplyDisplayText(reply.text, ownUsername);
  // `PostMedia` reads only the media fields and the text (for alt), so the row
  // is handed to it in that shape rather than duplicating the renderer.
  const media = {
    media_urls: reply.media_urls,
    media_type: reply.media_type ?? undefined,
    text: reply.text,
  } as unknown as ThreadsPost;

  return (
    <div
      data-testid="received-reply"
      data-answered={reply.answered ? "true" : "false"}
      className="px-5 py-3"
    >
      {/* Low quality and gone-from-X rows stay listed — the user paid to save
          them — but read as secondary. */}
      <div
        className={cn(
          "flex gap-3",
          (reply.low_quality || reply.unavailable) && "opacity-60",
        )}
      >
        <div className="shrink-0 pt-0.5">
          <AccountAvatar
            avatarUrl={author.avatar_url}
            username={author.username}
            displayName={name}
            size={32}
            deferUntilVisible
          />
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-center gap-1.5">
            <span className="min-w-0 truncate text-sm font-semibold">{name}</span>
            <VerifiedBadge type={author.verified ? "blue" : null} />
            {handle && (
              <span className="ltr-run hidden min-w-0 truncate text-xs text-muted-foreground sm:block">
                {handle}
              </span>
            )}
            <span aria-hidden className="text-xs text-muted-foreground">
              ·
            </span>
            <TimeLink href={reply.permalink} iso={reply.posted_at} platform={platform} />
            {!reply.answered && (
              <span
                data-testid="received-reply-unanswered"
                className={cn(
                  "ml-auto shrink-0 whitespace-nowrap rounded-xl border border-spot-text/40 bg-spot/10 px-1.5 py-px text-[11px] leading-4",
                  DATA_ACCENT_TEXT,
                )}
              >
                {intl.formatMessage({ id: "connectors.reply.unanswered", defaultMessage: "Unanswered" })}
              </span>
            )}
          </div>

          {text && (
            <p className="mt-0.5 whitespace-pre-wrap break-words text-sm">{text}</p>
          )}

          <PostMedia post={media} platform={platform ?? undefined} />

          <RowFooter reply={reply} platform={platform} />

          {reply.answered && (
            <MyAnswer answer={reply.my_answer} repliedTo={author.username} platform={platform} />
          )}

          {reply.pending_answer && (
            <PendingAnswer key={reply.pending_answer.post_id} answer={reply.pending_answer} repliedTo={author.username} />
          )}
        </div>
      </div>
    </div>
  );
}

/**
 * Metrics that are above zero, plus the two state tags. A row of zeroes says
 * nothing, so with no metric and no tag the footer is not rendered at all.
 */
function RowFooter({ reply, platform }: { reply: AccountDataReceivedReply; platform: string | null }) {
  const intl = useIntl();
  const metrics = visibleMetrics(reply.metrics);
  if (metrics.length === 0 && !reply.low_quality && !reply.unavailable) return null;
  return (
    <div
      data-testid="received-reply-metrics"
      className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground"
    >
      <ReplyMetricItems metrics={metrics} />
      {reply.low_quality && (
        <Tag>{intl.formatMessage({ id: "connectors.reply.low_quality", defaultMessage: "low quality" })}</Tag>
      )}
      {reply.unavailable && (
        <Tag>
          {intl.formatMessage(
            { id: "connectors.reply.no_longer_on", defaultMessage: "no longer on {network}" },
            { network: networkOf(platform) },
          )}
        </Tag>
      )}
    </div>
  );
}

function MyAnswer({
  answer,
  repliedTo,
  platform,
}: {
  answer: AccountDataReceivedReply["my_answer"];
  repliedTo: string | null;
  platform: string | null;
}) {
  const intl = useIntl();
  if (!answer) return null;
  const text = answerDisplayText(answer.text, repliedTo);
  // Absent for an answer known only from the thread walk — nothing measured.
  const metrics = visibleMetrics(answer.metrics);
  return (
    // Below `sm` the icon goes and the padding shrinks, so the answer's text
    // sits almost on the reply text's own column instead of a step further in.
    <div
      data-testid="received-reply-answer"
      className="mt-2 rounded-lg border border-border/60 bg-muted/40 px-2.5 py-2 sm:flex sm:gap-2 sm:px-3"
    >
      <CornerDownRight
        className="mt-0.5 hidden size-3.5 shrink-0 text-muted-foreground sm:block"
        aria-hidden
      />
      <div className="min-w-0 flex-1">
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <span className="font-medium text-foreground">
            {intl.formatMessage({ id: "connectors.reply.your_answer", defaultMessage: "Your answer" })}
          </span>
          {(answer.permalink || answer.posted_at) && (
            <>
              <span aria-hidden>·</span>
              <TimeLink href={answer.permalink} iso={answer.posted_at} platform={platform} />
            </>
          )}
          {/* The ANSWER's provenance: the reply above is someone else's, so a
              chip there would claim we wrote it. Silent unless the answer went
              out through a connected AI app.

              The wrapper keeps it out of the line's flex shrink — it was the
              only item here that could shrink, so every pixel of overflow
              landed on it and clipped the app's name. It keeps its width now;
              the text gives way. The `isAgentWrite` test mirrors the chip's own so the
              wrapper — and its gap — is absent from every answer with no
              chip. */}
          {isAgentWrite(answer.created_via) && (
            <span className="flex shrink-0">
              <ViaAiAppChip
                createdVia={answer.created_via}
                clientKind={answer.mcp_client_kind}
                clientLabel={answer.mcp_client_label}
              />
            </span>
          )}
        </p>
        {/* Text is null when the answer is known from the thread but was never
            archived as one of the user's replies. */}
        {text && (
          <p className="mt-0.5 line-clamp-4 whitespace-pre-wrap break-words text-sm">
            {text}
          </p>
        )}
        {metrics.length > 0 && (
          <div
            data-testid="received-reply-answer-metrics"
            className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground"
          >
            <ReplyMetricItems metrics={metrics} />
          </div>
        )}
      </div>
    </div>
  );
}

function Tag({ children }: { children: string }) {
  return (
    <span className="shrink-0 whitespace-nowrap rounded-xl border border-line2 px-1.5 py-px text-[11px]">
      {children}
    </span>
  );
}
