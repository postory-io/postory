"use client";

import { ReplyTargetLine } from "@/components/post/ReplyTargetLine";
import { MediaTile } from "@/components/post/media/MediaTile";
import { PostMediaLayout } from "@/components/post/media/PostMediaLayout";
import { layoutMedia, placeholderRatio, presetFor } from "@/components/post/media/mediaLayout";
import { useMediaSizes } from "@/components/post/useMediaSizes";
import { mediaKindOf } from "@/lib/mediaTypes";
import { atHandle, platformLabel } from "@/lib/platformNames";
import type { PostMedia } from "@/types/post";
import type { components } from "@/types/api.generated";

/**
 * `reply_to` is spelled out here rather than read off the generated schema:
 * the backend is adding it to `McpApprovalPreview` in the same wave, so this
 * intersection is what lets the screen compile before the contract is
 * regenerated. It is the same optional shape the generated type will carry
 * (`ReplyTargetResponse | null`), so the intersection stays a no-op afterwards
 * and this alias can be reduced back to the bare schema lookup whenever.
 */
export type McpDeliveryPreview = components["schemas"]["McpApprovalPreview"] & {
  reply_to?: components["schemas"]["ReplyTargetResponse"] | null;
};

/** `account.platform` (`mcp/publish_preview.py`); absent means X, the only
 * platform a preview covered before. Named from the one network
 * catalog (`platformLabel`), so every network it publishes to reads right. */
const DEFAULT_PLATFORM = "x";
export type ApprovalFormat = (id: string, values?: Record<string, string | number>) => string;

const isHttp = (url: string) => /^https?:\/\//i.test(url);

/** True when an attachment cannot be shown exactly as it will be sent — Allow stays off. */
export function hasUnshowableMedia(deliveries: McpDeliveryPreview[]): boolean {
  return deliveries.some((delivery) => delivery.parts.some((part) =>
    part.attachments.length !== part.media || part.attachments.some((media) => !isHttp(media.url))));
}

type ApprovalMedia = components["schemas"]["McpApprovalMedia"];

/**
 * A part's attachments as a post shows them (`mediaLayout`, the default
 * preset), every one in view — past the grid a strip, never "+N" — with their
 * file names under them. Public media URLs are the exact immutable attachments.
 */
function DeliveryMedia({ attachments, onMediaError }: { attachments: ApprovalMedia[]; onMediaError: () => void }) {
  const media = attachments.map((m, position): PostMedia => ({
    id: m.id, publicUrl: m.url, mediaType: mediaKindOf(null, m.mime_type), mimeType: m.mime_type,
    fileSize: 0, fileName: m.file_name, status: "uploaded", position, uploadedAt: null, expiresAt: null,
  }));
  const sizeOf = useMediaSizes(media);
  const preset = presetFor(null);
  const layout = layoutMedia(preset, media.map((item) => {
    const size = sizeOf(item);
    return size ? size.width / size.height : placeholderRatio(item.mediaType);
  }), { editable: true, density: "full" });
  if (!layout) return null;
  return (
    <figure className="space-y-1">
      <PostMediaLayout
        layout={layout}
        count={media.length}
        radius={preset.radius}
        gap={preset.gap}
        keyOf={(index) => media[index].id}
        renderTile={(index, { mode }) => {
          const item = media[index];
          const alone = mode === "single" && item.mediaType === "video";
          return <MediaTile item={item} fit={alone ? "contain" : "cover"} player={alone} className="size-full" onError={onMediaError} />;
        }}
      />
      <figcaption className="break-all text-xs text-muted-foreground">{attachments.map((m) => m.file_name).join(" · ")}</figcaption>
    </figure>
  );
}

/**
 * One delivery exactly as it will go out: account, time, audience, then every
 * part with its media. The approval page renders one for a single delivery and
 * one per item for an `answer_replies` batch. Messages come in as `f`
 * so the page keeps a single formatter.
 */
export function DeliveryPreview({ preview, f, onMediaError }: {
  preview: McpDeliveryPreview;
  f: ApprovalFormat;
  onMediaError: () => void;
}) {
  const account = preview.account;
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
        <dt>{f("mcp.approve.account")}</dt>
        <dd className="break-all font-medium">{platformLabel(account.platform ?? DEFAULT_PLATFORM)} · {account.handle ? atHandle(account.handle, account.platform ?? DEFAULT_PLATFORM) : account.display_name || account.connection_id}</dd>
        <dt>{f("mcp.approve.time")}</dt>
        {/* A reply batch takes the next available account slots after approval. */}
        <dd>{f(preview.reply_to ? "mcp.approve.reply_time" : "mcp.approve.now")}</dd>
        <dt>{f("mcp.approve.audience")}</dt>
        <dd>{preview.community_id ? f("mcp.approve.community", { id: preview.community_id }) : f("mcp.approve.timeline")}
          {preview.community_id && <span className="block">{f(preview.share_with_followers ? "mcp.approve.followers_yes" : "mcp.approve.followers_no")}</span>}
        </dd>
      </dl>
      {/* Above the copy, because the copy on its own reads as a stand-alone
          post: this delivery answers someone else's reply on X. */}
      <ReplyTargetLine replyTo={preview.reply_to} />
      {preview.parts.map((part) => <section key={part.n} className="space-y-3 rounded-2xl border p-4">
        <p className="text-xs text-muted-foreground">{f("mcp.approve.part", { n: part.n, chars: part.chars })}</p>
        <p className="whitespace-pre-wrap break-words">{part.text}</p>
        {part.attachments.some((media) => !isHttp(media.url)) && <p role="alert">{f("mcp.approve.media_error")}</p>}
        <DeliveryMedia attachments={part.attachments.filter((media) => isHttp(media.url))} onMediaError={onMediaError} />
      </section>)}
    </div>
  );
}
