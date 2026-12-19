"use client";

import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { ImpactSummary } from "@/components/media/ImpactSummary";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { apiErrorText } from "@/lib/apiErrorText";
import { reportClientError } from "@/lib/reportClientError";
import { studioMutationError } from "@/lib/studioMutationError";
import { ApiError } from "@/services/apiError";
import { deleteEverywhereImpact } from "@/services/chatAttachments";
import { ASSET_IN_USE, type MediaImpact } from "@/services/mediaLibrary";

/** What a chat file's Delete takes: from the chat only (the default), or from Media and its posts too. */
export interface ChatDeleteOptions {
  everywhere?: boolean;
  /** The user confirmed the posts, elements and skills that use the file lose it too. */
  force?: boolean;
}

/** Posts, elements or skills lose the file: the user is told so and the delete takes them with `force`. */
const holds = (impact: MediaImpact) => impact.posts.length > 0 || (impact.elements?.length ?? 0) > 0 || (impact.skills?.length ?? 0) > 0;

/**
 * "Delete everywhere": a chat video or image leaves its chat AND Media, its library file deleted.
 * Like the Media library's delete, it first reads what the delete takes — the space it frees and the
 * posts, chats, elements and skills that lose the file — and names them before the user confirms. A file that
 * came into use after that read (409 `asset_in_use`) is read again and asked once more.
 */
export function DeleteEverywhereDialog({ open, onOpenChange, kind, ids, onDelete }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  kind: "video" | "image";
  /** The chat photo ids to delete; several (the Media tab's ticked ones): the title and text say how many. */
  ids: string[];
  onDelete: (options: ChatDeleteOptions) => Promise<void>;
}) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const count = ids.length;
  const key = ids.join(",");
  const [read, setRead] = useState(0);
  const [preview, setPreview] = useState<{ key: string; read: number; impact?: MediaImpact; error?: string } | null>(null);
  const [again, setAgain] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open || !key) return;
    let active = true;
    deleteEverywhereImpact(key.split(",")).then((impact) => {
      if (active) setPreview({ key, read, impact });
    }).catch((error) => {
      if (active) setPreview({ key, read, error: apiErrorText(error, intl) || formatMessage({ id: "media_storage.load_failed", defaultMessage: "Couldn't load your library space" }) });
    });
    return () => { active = false; };
  }, [open, key, read, intl, formatMessage]);
  const current = preview?.key === key && preview.read === read ? preview : null;
  const impact = current?.impact;
  const held = impact ? holds(impact) : false;

  const close = (next: boolean) => {
    if (busy) return;
    if (!next) setAgain(false);
    onOpenChange(next);
  };
  const confirm = async () => {
    setBusy(true);
    try {
      await onDelete({ everywhere: true, force: held || again });
      setAgain(false);
      onOpenChange(false);
    } catch (err) {
      if (err instanceof ApiError && err.code === ASSET_IN_USE && !again) {
        // In use since the read: read it again and ask once more.
        setAgain(true);
        setRead((n) => n + 1);
        return;
      }
      toast.error(studioMutationError(err, formatMessage({ id: "chat.media.delete_everywhere_failed", defaultMessage: "Couldn't delete it. Try again." }), formatMessage));
      reportClientError("delete chat file everywhere", err);
      setAgain(false);
      onOpenChange(false);
    } finally {
      setBusy(false);
    }
  };
  return (
    <AlertDialog open={open} onOpenChange={close}>
      <AlertDialogContent data-testid="delete-everywhere-dialog">
        <AlertDialogHeader>
          <AlertDialogTitle>
            {count > 1
              ? formatMessage({ id: "chat.media.delete_everywhere_title_many", defaultMessage: "Delete {count} files everywhere?" }, { count })
              : kind === "video"
              ? formatMessage({ id: "chat.media.delete_everywhere_title_video", defaultMessage: "Delete this video everywhere?" })
              : formatMessage({ id: "chat.media.delete_everywhere_title_image", defaultMessage: "Delete this image everywhere?" })}
          </AlertDialogTitle>
          <AlertDialogDescription data-testid="delete-everywhere-text">
            {held
              ? formatMessage(
                { id: "chat.media.delete_everywhere_text_held", defaultMessage: "{count, plural, one {It's removed from this chat, from Media and from the places below.} other {They're removed from this chat, from Media and from the places below.}} This can't be undone." },
                { count },
              )
              : count > 1
              ? formatMessage({ id: "chat.media.delete_everywhere_text_many", defaultMessage: "They're removed from this chat and from Media. This can't be undone." })
              : formatMessage({ id: "chat.media.delete_everywhere_text", defaultMessage: "It's removed from this chat and from Media. This can't be undone." })}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {impact && impact.files > 0 && <ImpactSummary impact={impact} />}
        {current?.error && <p role="alert">{current.error}</p>}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>{formatMessage({ id: "media_library.keep", defaultMessage: "Keep it" })}</AlertDialogCancel>
          <AlertDialogAction
            data-testid="delete-everywhere-confirm"
            disabled={busy || !impact}
            variant="danger"
            onClick={(event) => {
              event.preventDefault(); // stays open while it deletes, and for the in-use question
              void confirm();
            }}
          >
            {busy && <Loader2 className="size-4 animate-spin" aria-hidden />}
            {again
              ? formatMessage({ id: "chat.media.delete_everywhere_anyway", defaultMessage: "Delete anyway" })
              : formatMessage({ id: "chat.media.delete_everywhere_confirm", defaultMessage: "Delete everywhere" })}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
