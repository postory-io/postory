"use client";

import { useState } from "react";
import Link from "next/link";
import { Frame, Images, Loader2 } from "lucide-react";
import { useIntl } from "react-intl";

import { ChatPhotoDialog } from "@/components/chat/attachments/ChatPhotoDialog";
import { chatFileName, chatPhotoLabel } from "@/components/chat/attachments/chatPhotoLabel";
import { useChatPhotoBackdrop } from "@/components/chat/attachments/useChatPhotoBackdrop";
import { useAddAsElement } from "@/components/elements/useAddAsElement";
import { ElementsIcon } from "@/components/layout/app-nav";
import { AudioRow } from "@/components/media/audio";
import { Hint } from "@/components/ui/tooltip";
import { VideoPlayer } from "@/components/ui/video-player";
import type { ChatPhoto, SavedMediaFile } from "@/types/session";

import { MediaRail, MediaRailButton } from "./MediaResultFrame";

/**
 * Files a reply saved to the user's Media (`media_saved`): a connector's, or an audio it cut or joined.
 * A video plays at its own size (a downloaded one shows in the chat). An audio is its playable row, named by its number in the chat ("Audio 2 · Song.mp3": what the words name it by), an image small, each with "Add as element" (an audio becomes a voice) and "Open in
 * Media" as small icons named in tooltips (before an audio's length, which stays last), shown on hover, keyboard focus and always on touch — as the chat's photos
 * and videos have them ("…").
 * A picture put on a background or a video's still (`large`; the still may be in the chat alone, no `assetId`) is shown at its own shape and opens the chat's photo viewer.
 */
const ICON = "tap-target inline-flex size-8 items-center justify-center rounded-full text-dim transition-colors hover:bg-foreground/[0.08] hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60";
const asPhoto = (file: SavedMediaFile): ChatPhoto | null =>
  file.large && file.mediaType === "image" && file.url && file.chatPhotoId
    ? { id: file.chatPhotoId, n: file.photoN ?? undefined, url: file.url, width: file.width, height: file.height }
    : null;

export function SavedMediaCard({ files }: { files: SavedMediaFile[] }) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const addAsElement = useAddAsElement("chat_media");
  const backdrop = useChatPhotoBackdrop();
  const [open, setOpen] = useState<ChatPhoto | null>(null);
  if (!files.length) return null;
  const pictures = files.flatMap((file) => asPhoto(file) ?? []);
  const addLabel = formatMessage({ id: "elements.add_as.action", defaultMessage: "Add as element" });
  const openLabel = formatMessage({ id: "studio.saved_media.open", defaultMessage: "Open in Media" });
  const actions = (file: SavedMediaFile) => (
    <span className="flex max-w-0 items-center gap-0.5 overflow-hidden opacity-0 transition-[max-width,opacity] group-hover/saved:max-w-20 group-hover/saved:opacity-100 group-focus-within/saved:max-w-20 group-focus-within/saved:opacity-100 [@media(hover:none)]:max-w-20 [@media(hover:none)]:opacity-100">
      <Hint content={addLabel}>
        <button type="button" disabled={addAsElement.busy} onClick={() => file.assetId && void addAsElement.start({ assetId: file.assetId, voice: file.voice })}
          className={ICON} aria-label={addLabel} data-testid="saved-media-add-element">
          {addAsElement.busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <ElementsIcon className="size-4" aria-hidden />}
        </button>
      </Hint>
      <Hint content={openLabel}>
        <Link href="/media-library" className={ICON} aria-label={openLabel} data-testid="saved-media-open">
          <Images className="size-4" aria-hidden />
        </Link>
      </Hint>
    </span>
  );
  return (
    <div data-testid="saved-media-card" className="flex w-full max-w-[88%] flex-col gap-1.5 py-1">
      {files.map((file) => {
        const picture = asPhoto(file);
        if (picture) {
          const label = chatPhotoLabel(picture, intl);
          return (
            <div key={file.assetId ?? file.chatPhotoId} className="group/media relative w-fit max-w-full">
            <button type="button" onClick={() => setOpen(picture)} data-testid="saved-media-picture"
              aria-label={formatMessage({ id: "chat.attach.open", defaultMessage: "Open {photo}" }, { photo: label })}
              className="block max-w-full cursor-pointer overflow-hidden rounded-xl bg-panel transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              {/* eslint-disable-next-line @next/next/no-img-element -- a library file's own URL; its size holds the place while it loads */}
              <img src={file.url ?? undefined} alt={label} width={file.width ?? undefined} height={file.height ?? undefined}
                className="h-auto max-h-80 w-auto max-w-full" />
            </button>
            {backdrop.inChat && (
              <MediaRail>
                <MediaRailButton label={formatMessage({ id: "backdrop.action", defaultMessage: "Put on a background" })} testId="saved-media-backdrop" onClick={() => backdrop.start(picture)}>
                  <Frame className="size-4" aria-hidden />
                </MediaRailButton>
              </MediaRail>
            )}
            </div>
          );
        }
        if (file.mediaType === "video" && file.url) {
          return (
            <div key={file.assetId ?? file.chatPhotoId} data-testid="saved-media-video" className="group/saved w-full max-w-md">
              <VideoPlayer wrapperClassName="max-w-md" src={`${file.url}#t=0.1`} controls preload="metadata" playsInline
                aria-label={file.name} className="max-h-[28rem] w-full rounded-xl bg-panel" />
              <div className="flex h-9 min-w-0 items-center gap-3 px-1">
                <span className="min-w-0 flex-1 truncate text-xs text-dim">{file.name}</span>
                <span className="shrink-0">{actions(file)}</span>
              </div>
            </div>
          );
        }
        return file.mediaType === "audio" && file.url ? (
          <AudioRow key={file.assetId ?? file.chatPhotoId} className="group/saved" actionBeforeLength src={file.url} durationSeconds={file.durationSeconds}
            name={file.audioN ? `${chatFileName("audio", file.audioN, intl)} · ${file.name}` : file.name} action={actions(file)} />
        ) : (
          <div key={file.assetId ?? file.chatPhotoId} data-testid="saved-media-file"
            className="group/saved flex h-14 w-full min-w-0 items-center gap-3 rounded-xl border border-line bg-card pr-3 pl-2">
            {file.url && file.mediaType === "image" && (
              // eslint-disable-next-line @next/next/no-img-element -- a library file's own URL, shown small
              <img src={file.url} alt="" className="size-10 shrink-0 rounded-md object-cover" />
            )}
            <span className="min-w-0 flex-1 truncate text-sm font-medium text-foreground">{file.name}</span>
            <span className="shrink-0">{actions(file)}</span>
          </div>
        );
      })}
      {addAsElement.dialog}
      {backdrop.dialog}
      <ChatPhotoDialog photo={open} onOpenChange={(next) => { if (!next) setOpen(null); }} siblings={pictures} onNavigate={setOpen} />
    </div>
  );
}
