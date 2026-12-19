"use client";

import { useIntl } from "react-intl";

import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { MediaTile } from "@/components/post/media/MediaTile";
import { MONO_META_CLASS } from "@/components/studio/chassis";
import type { StudioAccountRef } from "@/components/studio/workspace/types";
import type { PublishPreview } from "@/types/session";

/** Only a web URL loads as a thumbnail (the user's own uploads: `PostMedia.public_url`). */
function webUrl(url: string | null): string | null {
  return url && /^https?:\/\//i.test(url) ? url : null;
}

/**
 * The publish confirmation's versions, one block each, when the accounts get
 * different ones: the accounts a version goes to, then every part
 * in full — its finisher and first comment labelled — with its media as thumbnails.
 */
export function PublishPreviewBlocks({ previews, accounts }: { previews: PublishPreview[]; accounts: StudioAccountRef[] }) {
  const { formatMessage } = useIntl();
  return (
    <div data-testid="publish-preview-versions" className="divide-y divide-line2 border-b border-line2">
      {previews.map((version) => {
        const owners = version.connectionIds
          .map((id) => accounts.find((account) => account.id === id))
          .filter((account): account is StudioAccountRef => !!account);
        return (
          <section key={version.connectionIds.join(",")} data-testid="publish-preview-version" className="bg-card px-4 py-3">
            <header className="mb-2 flex items-center gap-2">
              <div className="flex items-center -space-x-1.5">
                {owners.map((account) => (
                  <PlatformAvatar
                    key={account.id}
                    platform={account.platform}
                    avatarUrl={account.platform_avatar_url}
                    username={account.platform_username}
                    displayName={account.platform_display_name}
                    size={18}
                    badgeSize={12}
                    className="ring-2 ring-card"
                  />
                ))}
              </div>
              <span translate="no" className={`truncate text-dim notranslate ${MONO_META_CLASS}`}>{version.label}</span>
            </header>
            <ol className="space-y-2">
              {version.parts.map((part, index) => (
                <li key={index} className="space-y-1.5">
                  {part.kind && (
                    <span className={`text-dim ${MONO_META_CLASS}`}>
                      {part.kind === "finisher"
                        ? formatMessage({ id: "composer.preview.finisher", defaultMessage: "Finisher" })
                        : formatMessage({ id: "composer.preview.first_comment", defaultMessage: "First comment" })}
                    </span>
                  )}
                  <p translate="no" className="whitespace-pre-wrap break-words text-[15px] leading-relaxed text-ink notranslate">{part.text}</p>
                  {part.media.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {part.media.map((media) => {
                        const src = webUrl(media.url);
                        if (!src) return null;
                        return media.mimeType?.startsWith("audio/") ? (
                          // An audio file: its sound mark, small, as a calendar thumbnail.
                          <MediaTile
                            key={media.id}
                            item={{ publicUrl: src, mediaType: "audio", mimeType: media.mimeType }}
                            small
                            className="size-16 rounded-lg border border-line2"
                          />
                        ) : media.mimeType?.startsWith("video/") ? (
                          // Its first frame under the ▶ every post's video tile shows.
                          <MediaTile
                            key={media.id}
                            item={{ publicUrl: src, mediaType: "video", mimeType: media.mimeType ?? "video/mp4" }}
                            small
                            className="size-16 rounded-lg border border-line2"
                          />
                        ) : (
                          // The user's own uploaded file, shown small: no next/image optimisation for it.
                          // eslint-disable-next-line @next/next/no-img-element
                          <img key={media.id} src={src} alt="" referrerPolicy="no-referrer" className="size-16 rounded-lg border border-line2 object-cover" />
                        );
                      })}
                    </div>
                  )}
                </li>
              ))}
            </ol>
          </section>
        );
      })}
    </div>
  );
}
