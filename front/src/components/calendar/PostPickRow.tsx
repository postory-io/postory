"use client";
import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";
import { CardNetworks } from "@/components/calendar/cards/CardAvatars";
import { CardMediaThumb } from "@/components/calendar/cards/CardMedia";
import { CardStatusPill } from "@/components/calendar/cards/CardStatusPill";
import { cardStatusTitle } from "@/components/calendar/cards/cardStatus";
import { Button } from "@/components/ui/button";
import { useClientNow } from "@/hooks/useClientNow";
import {
  listCardAccounts,
  listCardNetworks,
  listCardStatus,
  listCardStatusInput,
} from "@/app/[lang]/(protected)/calendar/_lib/list/listCardVocabulary";
import type { ConnectorResponse } from "@/types/connector";
import type { Post } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";

interface Props {
  post: Post;
  rows: ScheduledPost[] | undefined;
  connectors: ConnectorResponse[];
  onUse: () => void;
  using: boolean;
}

/**
 * One post in the "Schedule an existing post" picker: read
 * only — its channels, status and when, three lines of its copy, its first
 * media — and one labelled "Use this post". Editing stays in the composer the
 * pick opens; the posts list's card (an editor in place) is not a pick target.
 */
export function PostPickRow({ post, rows, connectors, onUse, using }: Props) {
  const intl = useIntl();
  const now = useClientNow();
  const tab = post.status === "scheduled" ? "scheduled" : "draft";
  const input = listCardStatusInput(post, rows, tab);
  const { kind, at, failureCode, nextPart } = listCardStatus(input.rows, input.publishedAt, now, input.archived, input.platformDeleted);
  const statusRow = input.rows.find((r) => r.status === "failed") ?? input.rows[0];
  const title = cardStatusTitle(
    kind,
    {
      failureCode: failureCode ?? null,
      mediaReason: statusRow?.mediaReason ?? null,
      socialConnectionPlatform: statusRow?.socialConnectionPlatform ?? post.socialConnectionPlatform ?? null,
      status: statusRow?.status ?? kind,
      publishedPartCount: statusRow?.publishedPartCount ?? 0,
      deliveryStage: statusRow?.deliveryStage,
      nextPart,
    },
    intl,
  );
  const accounts = listCardNetworks(post, listCardAccounts(post, rows, connectors), connectors);
  const when = at
    ? intl.formatDate(at, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
    : intl.formatMessage(
        { id: "calendar.select_post.edited", defaultMessage: "Edited {date}" },
        { date: intl.formatDate(post.updatedAt, { month: "short", day: "numeric" }) },
      );
  const parts = 1 + post.segments.length;
  // Blank lines collapsed: each of the snippet's three lines carries copy.
  const snippet = post.content
    .split("\n")
    .filter((line) => line.trim() !== "")
    .join("\n");
  const text = snippet || intl.formatMessage({ id: "calendar.card.empty", defaultMessage: "No text" });
  const media = post.media
    .filter((m) => m.status === "uploaded")
    .map((m) => ({ url: m.publicUrl, mediaType: m.mediaType, ...(m.mediaType === "audio" && { name: m.fileName }) }));
  const useLabel = intl.formatMessage({ id: "calendar.select_post.use", defaultMessage: "Use this post" });

  return (
    <div data-testid="post-pick-row" data-post-id={post.id} className="grid grid-cols-1 gap-x-3 gap-y-2.5 rounded-xl border border-border bg-card p-3 sm:grid-cols-[minmax(0,1fr)_auto]">
      <div className="flex min-w-0 items-center gap-2 sm:col-start-1 sm:row-start-1">
        <CardNetworks rows={accounts} size={16} max={3} />
        <CardStatusPill kind={kind} title={title} failureCode={failureCode} nextPart={nextPart} />
        <span className="min-w-0 truncate text-xs text-foreground-tertiary">
          {when}
          {parts > 1 && (
            <>
              {" · "}
              {intl.formatMessage(
                { id: "calendar.select_post.thread_parts", defaultMessage: "{count, plural, one {# post} other {# posts}}" },
                { count: parts },
              )}
            </>
          )}
        </span>
      </div>
      <div className="flex min-w-0 gap-3 sm:col-span-2">
        <p className="line-clamp-3 min-w-0 flex-1 whitespace-pre-line break-words text-sm leading-snug text-foreground">
          {text}
        </p>
        {media.length > 0 && <CardMediaThumb media={media} className="size-14 rounded-md" />}
      </div>
      {/* Beside the status on a laptop; under the copy, full width, on a phone. */}
      <div className="order-last flex sm:order-none sm:col-start-2 sm:row-start-1 sm:items-center">
        <Button
          variant="outline"
          size="sm"
          onClick={onUse}
          disabled={using}
          className="max-sm:h-11 max-sm:w-full"
        >
          {using && <Loader2 className="size-4 animate-spin" />}
          {useLabel}
        </Button>
      </div>
    </div>
  );
}
