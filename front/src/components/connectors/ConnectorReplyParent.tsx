"use client";

import Image from "next/image";
import { useState } from "react";
import { ExternalLink, Eye, Heart, MessageCircle, Quote } from "lucide-react";
import { useIntl } from "react-intl";

import type { ThreadsPost } from "@/types/connector";
import { formatNumber, openOnLabel } from "./connectorInsightsFormat";
import { Hint } from "@/components/ui/tooltip";

function blueskyPostKey(id: string): string | null {
  if (id.startsWith("http://") || id.startsWith("https://")) return null;
  const key = id.startsWith("at://") ? id.split("/").at(-1) : id;
  return key?.trim() || null;
}

export function buildReplyParentLinks(
  platform: string,
  parent: ThreadsPost,
  inReplyToId?: string | null,
): { profileHref?: string; parentHref?: string } {
  const author = parent.author_username?.replace(/^@/, "").trim();
  if (!author) return { parentHref: parent.permalink || undefined };

  const encodedAuthor = encodeURIComponent(author);
  const parentId = parent.id || inReplyToId || null;
  let profileHref: string | undefined;
  let generatedPostHref: string | undefined;

  if (platform === "x") {
    profileHref = `https://x.com/${encodedAuthor}`;
    if (parentId) {
      generatedPostHref = `${profileHref}/status/${encodeURIComponent(parentId)}`;
    }
  } else if (platform === "threads") {
    profileHref = `https://www.threads.com/@${encodedAuthor}`;
  } else if (platform === "bluesky") {
    profileHref = `https://bsky.app/profile/${encodedAuthor}`;
    const postKey = parentId ? blueskyPostKey(parentId) : null;
    if (postKey) {
      generatedPostHref = `${profileHref}/post/${encodeURIComponent(postKey)}`;
    }
  }

  return {
    profileHref,
    parentHref: parent.permalink || generatedPostHref || profileHref,
  };
}

interface ConnectorReplyParentProps {
  parent: ThreadsPost;
  platform: string;
  inReplyToId?: string | null;
}

export function ConnectorReplyParent({
  parent,
  platform,
  inReplyToId,
}: ConnectorReplyParentProps) {
  const intl = useIntl();
  const fmt = (n: number) => formatNumber(n, intl.locale);
  const parentAuthor = parent.author_username;
  const parentName = parent.author_display_name || parentAuthor;
  const parentAvatar = parent.author_avatar_url;
  const { parentHref, profileHref } = buildReplyParentLinks(
    platform,
    parent,
    inReplyToId,
  );
  const [parentAvatarFailed, setParentAvatarFailed] = useState(false);

  return (
    <div className="mb-2 ml-1 border-l-2 border-muted pl-3 pb-2 opacity-80">
      <div className="flex items-center gap-2 mb-1">
        {parentAvatar && !parentAvatarFailed ? (
          <Image
            src={parentAvatar}
            alt={parentName || intl.formatMessage({ id: "connectors.post.avatar_alt", defaultMessage: "Avatar" })}
            width={20}
            height={20}
            className="size-5 rounded-full object-cover shrink-0"
            onError={() => setParentAvatarFailed(true)}
          />
        ) : (
          <div className="size-5 rounded-full bg-muted flex items-center justify-center shrink-0">
            <Quote className="size-2.5 text-muted-foreground" />
          </div>
        )}
        <div className="flex items-baseline gap-1.5 min-w-0 flex-1">
          <span className="text-xs text-muted-foreground shrink-0">
            {intl.formatMessage({ id: "connectors.post.replying_to", defaultMessage: "Replying to" })}
          </span>
          {parentAuthor && profileHref ? (
            <a
              href={profileHref}
              target="_blank"
              rel="noopener noreferrer"
              className="ltr-run text-xs font-medium truncate hover:underline"
            >
              @{parentAuthor}
            </a>
          ) : parentAuthor ? (
            <span className="ltr-run text-xs font-medium truncate">@{parentAuthor}</span>
          ) : (
            <span className="text-xs italic text-muted-foreground">
              {intl.formatMessage({ id: "connectors.post.unknown_parent", defaultMessage: "unknown" })}
            </span>
          )}
          {parentName && parentName !== parentAuthor && (
            <span className="text-xs text-muted-foreground truncate">({parentName})</span>
          )}
        </div>
        {parentHref && (
          <Hint content={openOnLabel(intl, platform)}>
            <a
              href={parentHref}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={openOnLabel(intl, platform)}
              className="tap-target text-muted-foreground hover:text-foreground shrink-0"
            >
              <ExternalLink className="size-3" />
            </a>
          </Hint>
        )}
      </div>
      {parent.text && (
        <p className="text-sm whitespace-pre-wrap break-words text-muted-foreground line-clamp-4">
          {parent.text}
        </p>
      )}
      <div className="flex items-center gap-4 mt-1.5 text-muted-foreground text-[11px]">
        <span className="flex items-center gap-1">
          <Heart className="size-3" />
          {parent.likes > 0 && fmt(parent.likes)}
        </span>
        <span className="flex items-center gap-1">
          <MessageCircle className="size-3" />
          {parent.replies > 0 && fmt(parent.replies)}
        </span>
        <span className="flex items-center gap-1">
          <Eye className="size-3" />
          {parent.views > 0 && fmt(parent.views)}
        </span>
      </div>
    </div>
  );
}
