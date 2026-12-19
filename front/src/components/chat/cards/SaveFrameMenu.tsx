"use client";

import { BookmarkPlus, Camera, Download, Paperclip } from "lucide-react";
import { useRouter } from "next/navigation";
import { useRef, type RefObject } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import type { ComposerFill } from "@/components/chat/imageMode/useComposerImageSettings";
import {
  DropdownMenuItem, DropdownMenuSub, DropdownMenuSubContent, DropdownMenuSubTrigger,
} from "@/components/ui/dropdown-menu";
import { apiErrorText } from "@/lib/apiErrorText";
import { reportClientError } from "@/lib/reportClientError";
import { ApiError } from "@/services/api";

import { downloadFrame, frameAsChatPhoto, frameToLibrary, type FrameSource } from "./videoFrame";

type Action = "library" | "download" | "message";

/**
 * Save frame: the still at the moment the player stands on — saved to Media, downloaded, or put in
 * the message for the next generation. An item of the media viewer's ⋯ whose choices open beside it;
 * opening them pauses the clip, so the frame is the one on screen.
 */
export function SaveFrameMenu({ source, player, compose, onSaved, testId, disabled = false }: {
  source: FrameSource | null;
  player: RefObject<HTMLVideoElement | null>;
  /** The composer: Add to message puts the frame there. None (a read-only view): no such item. */
  compose?: (fill: ComposerFill) => void;
  /** After Save to library put a new file there (the Media page shows it). */
  onSaved?: () => void;
  testId: string;
  disabled?: boolean;
}) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const router = useRouter();
  const moment = useRef(0);
  const label = formatMessage({ id: "ai_video.frame.save", defaultMessage: "Save frame" });
  if (!source) return null;

  const openLibrary = {
    label: formatMessage({ id: "chat.attach.open_library", defaultMessage: "Open library" }),
    onClick: () => router.push("/media-library"),
  };

  const run = async (action: Action) => {
    const at = moment.current;
    try {
      if (action === "download") {
        await downloadFrame(source, at);
      } else if (action === "message") {
        const photo = await frameAsChatPhoto(source, at);
        compose?.({ photos: [{ kind: "chat_photo", photo }] });
      } else {
        const asset = await frameToLibrary(source, at);
        if (!asset.duplicate) onSaved?.();
        toast.success(asset.duplicate
          ? formatMessage({ id: "chat.attach.already_in_library", defaultMessage: "Already in your library" })
          : formatMessage({ id: "ai_video.frame.saved", defaultMessage: "Frame saved to your library" }), { action: openLibrary });
      }
    } catch (err) {
      if (err instanceof ApiError && err.code === "media_library_full") {
        toast.error(formatMessage({ id: "chat.attach.library_full", defaultMessage: "Your media library is full" }), {
          description: formatMessage({ id: "chat.attach.library_full_hint", defaultMessage: "Free up space or get more in your library, then try again." }),
          action: openLibrary,
        });
      } else {
        toast.error(formatMessage({ id: "ai_video.frame.failed", defaultMessage: "Couldn't save the frame" }), {
          description: apiErrorText(err, intl),
        });
        if (!(err instanceof ApiError)) reportClientError("save video frame", err);
      }
    }
  };

  const items = (
    <>
      <DropdownMenuItem data-testid={`${testId}-library`} onSelect={() => void run("library")}>
        <BookmarkPlus className="size-4" aria-hidden />
        {formatMessage({ id: "ai_video.frame.to_library", defaultMessage: "Save to library" })}
      </DropdownMenuItem>
      <DropdownMenuItem data-testid={`${testId}-download`} onSelect={() => void run("download")}>
        <Download className="size-4" aria-hidden />
        {formatMessage({ id: "ai_video.frame.download", defaultMessage: "Download" })}
      </DropdownMenuItem>
      {compose && (
        <DropdownMenuItem data-testid={`${testId}-message`} onSelect={() => void run("message")}>
          <Paperclip className="size-4" aria-hidden />
          {formatMessage({ id: "ai_video.frame.to_message", defaultMessage: "Attach to message" })}
        </DropdownMenuItem>
      )}
    </>
  );
  // The still is the moment the player stands on when the choices open: the clip stops there.
  const hold = (open: boolean) => {
    if (!open) return;
    const video = player.current;
    if (video && !video.paused) video.pause();
    moment.current = video?.currentTime ?? 0;
  };
  return (
    <DropdownMenuSub onOpenChange={hold}>
      <DropdownMenuSubTrigger disabled={disabled} data-testid={testId} className="gap-2">
        <Camera className="size-4" aria-hidden />
        {label}
      </DropdownMenuSubTrigger>
      <DropdownMenuSubContent className="min-w-48 [&_[role=menuitem]]:min-h-10 [&_[role=menuitem]]:gap-2" data-testid={`${testId}-menu`}>
        {items}
      </DropdownMenuSubContent>
    </DropdownMenuSub>
  );
}
