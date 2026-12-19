"use client";

import Link from "next/link";
import { Images, Loader2 } from "lucide-react";
import { useIntl } from "react-intl";

import { chatFileName } from "@/components/chat/attachments/chatPhotoLabel";
import { useAddAsElement } from "@/components/elements/useAddAsElement";
import { ElementsIcon } from "@/components/layout/app-nav";
import { AudioRow } from "@/components/media/audio";
import { Hint } from "@/components/ui/tooltip";
import type { SavedMediaFile } from "@/types/session";

/**
 * Files a reply saved to the user's Media (`media_saved`): a connector's, or an audio it cut or joined.
 * An audio is its playable row, named by its number in the chat ("Audio 2 · Song.mp3": what the words name it by), an image or video small, each with "Add as element" (an audio becomes a voice) and "Open in
 * Media" as small icons named in tooltips (before an audio's length, which stays last), shown on hover, keyboard focus and always on touch — as the chat's photos
 * and videos have them ("…").
 */
const ICON = "inline-flex size-8 items-center justify-center rounded-full text-dim transition-colors hover:bg-foreground/[0.08] hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60";
export function SavedMediaCard({ files }: { files: SavedMediaFile[] }) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const addAsElement = useAddAsElement("chat_media");
  if (!files.length) return null;
  const addLabel = formatMessage({ id: "elements.add_as.action", defaultMessage: "Add as element" });
  const openLabel = formatMessage({ id: "studio.saved_media.open", defaultMessage: "Open in Media" });
  const actions = (file: SavedMediaFile) => (
    <span className="flex max-w-0 items-center gap-0.5 overflow-hidden opacity-0 transition-[max-width,opacity] group-hover/saved:max-w-20 group-hover/saved:opacity-100 group-focus-within/saved:max-w-20 group-focus-within/saved:opacity-100 [@media(hover:none)]:max-w-20 [@media(hover:none)]:opacity-100">
      <Hint content={addLabel}>
        <button type="button" disabled={addAsElement.busy} onClick={() => void addAsElement.start({ assetId: file.assetId, voice: file.voice })}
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
      {files.map((file) =>
        file.mediaType === "audio" && file.url ? (
          <AudioRow key={file.assetId} className="group/saved" actionBeforeLength src={file.url} durationSeconds={file.durationSeconds}
            name={file.audioN ? `${chatFileName("audio", file.audioN, intl)} · ${file.name}` : file.name} action={actions(file)} />
        ) : (
          <div key={file.assetId} data-testid="saved-media-file"
            className="group/saved flex h-14 w-full min-w-0 items-center gap-3 rounded-xl border border-line bg-card pr-3 pl-2">
            {file.url && file.mediaType === "image" && (
              // eslint-disable-next-line @next/next/no-img-element -- a library file's own URL, shown small
              <img src={file.url} alt="" className="size-10 shrink-0 rounded-md object-cover" />
            )}
            {file.url && file.mediaType === "video" && (
              <video src={file.url} muted preload="metadata" className="size-10 shrink-0 rounded-md object-cover" />
            )}
            <span className="min-w-0 flex-1 truncate text-sm font-medium text-foreground">{file.name}</span>
            <span className="shrink-0">{actions(file)}</span>
          </div>
        ),
      )}
      {addAsElement.dialog}
    </div>
  );
}
