"use client";

import { usePlanGate } from "@/components/billing/plans/usePlanGate";
import { Clapperboard, Download, Frame, Info, Loader2, MessageSquareText, Paperclip, Pencil, Trash2, Brush, X } from "lucide-react";
import { useMemo, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { useChatPhotoBackdrop } from "@/components/chat/attachments/useChatPhotoBackdrop";
import { ChatPhotoDialog, downloadPhoto } from "@/components/chat/attachments/ChatPhotoDialog";
import { type ChatDeleteOptions, DeleteEverywhereDialog } from "@/components/chat/cards/DeleteEverywhereDialog";
import type { ImageCardActions } from "@/components/chat/cards/ImageResultCard";
import { imageCardDetails } from "@/components/chat/cards/imageCardDetails";
import { MediaCheck, MediaNumber, MediaRail, MediaRailButton, MediaResultMenu, MediaVideoBadge } from "@/components/chat/cards/MediaResultFrame";
import { mediaSpecs } from "@/components/chat/cards/mediaSpecs";
import type { VideoCardActions } from "@/components/chat/cards/videoCardParts";
import { changeVideoFill, photoVideoFill, videoWritePostFill } from "@/components/chat/cards/videoCardFills";
import { VideoViewerDialog } from "@/components/chat/cards/VideoViewerDialog";
import type { ComposerFill } from "@/components/chat/imageMode/useComposerImageSettings";
import { useAddAsElement } from "@/components/elements/useAddAsElement";
import { ElementsIcon } from "@/components/layout/app-nav";
import { MediaTileVideoFrame } from "@/components/media/MediaTileVideoFrame";
import { anchorAt, keepAnchor, NO_ANCHOR, selectRange, type RangeAnchor } from "@/components/media/rangeSelection";
import { ViewerMenuItem } from "@/components/media/MediaViewer";
import { useAiImageModels } from "@/components/media/useAiImageModels";
import { useAiVideoGeneration } from "@/components/media/useAiVideoGeneration";
import { MdOutlineEditCalendar, RiHdLine } from "@/components/ui/reactIconsSubset";
import { canUpscale } from "@/components/media/aiVideoText";
import { UpscaleVideoDialog } from "@/components/media/UpscaleVideoDialog";
import { showNewest, UPSCALE_LINE } from "@/components/chat/cards/videoCardRun";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { DropdownMenuItem, DropdownMenuSeparator } from "@/components/ui/dropdown-menu";
import { Hint } from "@/components/ui/tooltip";
import { reportClientError } from "@/lib/reportClientError";
import { studioMutationError } from "@/lib/studioMutationError";
import { cn } from "@/lib/utils";
import { ApiError } from "@/services/apiError";
import { ASSET_IN_USE } from "@/services/mediaLibrary";
import type { ChatMessage, ChatPhoto } from "@/types/session";

import { chatMediaItems, filterChatMedia, type ChatMediaFilter, type ChatMediaItem } from "./chatMedia";

/** What the Media tab's tiles do; none: a read-only view (open and download only). */
export interface StudioMediaActions {
  /** Into the composer as references for the next message ("Photo 3" chips), the words kept. */
  attach: (photos: ChatPhoto[]) => void;
  /** The chat scrolled to the message holding it, which flashes once. */
  showInChat: (photoId: string) => void;
  /** A card's photo or words into the composer (Edit, Make a video, Write a post). */
  compose: (fill: ComposerFill) => void;
  /** The image cards' own actions: Edit and Write a post of a drawn image go the way its card's do. */
  image: ImageCardActions;
  /** The video cards' own actions (Edit of a made clip). */
  video?: VideoCardActions;
  /** One file off the chat (`everywhere`: from Media too), with no reload; `reload` reads the chat after. */
  remove: (photo: ChatPhoto, options?: ChatDeleteOptions) => Promise<void>;
  reload: () => Promise<void>;
}

interface StudioMediaTabProps {
  messages: readonly ChatMessage[];
  /** A turn runs: the server refuses a delete until it ends. */
  busy: boolean;
  actions?: StudioMediaActions;
}

/** "Photo 3" / "Video 5". */
function fileName(photo: ChatPhoto, formatMessage: ReturnType<typeof useIntl>["formatMessage"]): string {
  return photo.video
    ? formatMessage({ id: "ai_video.chat.video_n", defaultMessage: "Video {n}" }, { n: photo.n })
    : formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n: photo.n });
}

/**
 * The work panel's Media tab: every picture and clip of the chat — sent, drawn, made, joined —
 * as a grid of tiles, newest first, so a long video build needs no scrolling back through the chat to find one.
 * A click opens the file large; the paperclip puts it in the message as a reference; ⋯ has its card's actions (details, Edit, Make a video,
 * Write a post, Add as element, Download, Show in chat, Delete); ticked tiles (Shift for a range) go in the
 * message, download or delete together.
 */
export function StudioMediaTab({ messages, busy, actions }: StudioMediaTabProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const all = useMemo(() => chatMediaItems(messages), [messages]);
  const [filter, setFilter] = useState<ChatMediaFilter>("all");
  const shown = useMemo(() => filterChatMedia(all, filter), [all, filter]);
  const [picked, setPicked] = useState<string[]>([]);
  const anchor = useRef<RangeAnchor>(NO_ANCHOR);
  const [viewing, setViewing] = useState<ChatMediaItem | null>(null);
  const [everywhere, setEverywhere] = useState<ChatMediaItem[] | null>(null);
  const [fromChat, setFromChat] = useState<ChatMediaItem[] | null>(null);
  const [deleting, setDeleting] = useState(false);
  const addAsElement = useAddAsElement("chat_media");
  const backdrop = useChatPhotoBackdrop();
  const hasVideos = all.some((item) => item.photo.video);
  const { catalogue } = useAiVideoGeneration(hasVideos);

  // A file deleted (here or in the chat) leaves the selection.
  const live = new Set(all.map((item) => item.photo.id));
  const selected = all.filter((item) => picked.includes(item.photo.id) && live.has(item.photo.id));
  const selecting = selected.length > 0;
  const clear = () => { setPicked([]); anchor.current = NO_ANCHOR; };

  const toggle = (item: ChatMediaItem, event?: MouseEvent) => {
    const id = item.photo.id;
    if (event?.shiftKey) {
      const visible = shown.map((one) => ({ id: one.photo.id }));
      const result = selectRange(visible, selected.map((one) => ({ id: one.photo.id })), anchor.current, { id });
      anchor.current = result.anchor;
      setPicked(result.selected.map((one) => one.id));
      return;
    }
    anchor.current = picked.includes(id) ? keepAnchor(anchor.current, id) : anchorAt(id);
    setPicked((now) => (now.includes(id) ? now.filter((one) => one !== id) : [...now, id]));
  };

  const attach = (items: ChatMediaItem[]) => {
    if (!actions || items.length === 0) return;
    actions.attach(items.map((item) => item.photo));
    toast.success(items.length === 1
      ? formatMessage({ id: "studio.media.attached_one", defaultMessage: "{name} attached to your message" }, { name: fileName(items[0].photo, formatMessage) })
      : formatMessage({ id: "studio.media.attached_many", defaultMessage: "{count} files attached to your message" }, { count: items.length }));
  };

  /**
   * Each file off the chat in turn (each takes the chat's lease), then one read. Files that posts, elements or
   * skills hold are asked about together: the error carries all their posts for the dialog's second question.
   */
  const removeMany = async (items: ChatMediaItem[], options: ChatDeleteOptions = {}) => {
    if (!actions) return;
    const inUse: Record<string, unknown[]> = { post_ids: [], elements: [], skills: [] };
    let held = false;
    let failure: unknown = null;
    for (const item of items) {
      try {
        await actions.remove(item.photo, options);
      } catch (err) {
        if (err instanceof ApiError && err.code === ASSET_IN_USE && !options.force) {
          held = true;
          for (const key of Object.keys(inUse)) {
            const list = err.detailData?.[key];
            if (Array.isArray(list)) inUse[key].push(...list);
          }
        } else {
          failure ??= err;
        }
      }
    }
    await actions.reload();
    if (held) throw new ApiError(409, { code: ASSET_IN_USE, post_ids: [...new Set(inUse.post_ids)], elements: inUse.elements, skills: inUse.skills });
    if (failure) throw failure;
  };

  const deleteFromChat = async (items: ChatMediaItem[]) => {
    setDeleting(true);
    try {
      await removeMany(items);
      setPicked((now) => now.filter((id) => !items.some((item) => item.photo.id === id)));
    } catch (err) {
      toast.error(studioMutationError(err, formatMessage({ id: "studio.media.delete_failed", defaultMessage: "Couldn't delete some files. Try again." }), formatMessage));
      reportClientError("delete chat media", err);
    } finally {
      setDeleting(false);
    }
  };

  const download = async (items: ChatMediaItem[]) => {
    for (const item of items) await downloadPhoto(item.photo, fileName(item.photo, formatMessage));
  };

  const busyHint = formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" });
  const filters: Array<{ id: ChatMediaFilter; label: string }> = [
    { id: "all", label: formatMessage({ id: "studio.media.filter_all", defaultMessage: "All" }) },
    { id: "photos", label: formatMessage({ id: "studio.media.filter_photos", defaultMessage: "Photos" }) },
    { id: "videos", label: formatMessage({ id: "studio.media.filter_videos", defaultMessage: "Videos" }) },
  ];

  if (all.length === 0) {
    return (
      <div data-testid="studio-media-empty" className="flex flex-col items-center gap-2 px-4 py-12 text-center">
        <p className="text-sm text-ink">{formatMessage({ id: "studio.media.empty_title", defaultMessage: "No media in this chat yet" })}</p>
        <p className="max-w-xs text-sm text-dim">
          {formatMessage({ id: "studio.media.empty_body", defaultMessage: "Photos and videos you send, draw or make here appear in this tab." })}
        </p>
      </div>
    );
  }

  return (
    <div data-testid="studio-media-tab" className="flex flex-col gap-3">
      {/* The bar: the filter, or what the ticked files can do. Stays on top as the grid scrolls. */}
      <div className="sticky -top-4 z-20 -mx-4 -mt-4 flex min-h-12 flex-wrap items-center gap-1 border-b border-line2 bg-panel px-4 py-2">
        {selecting ? (
          <>
            <Button variant="ghost" size="xs" onClick={clear} data-testid="studio-media-clear" className="gap-1 text-muted-foreground hover:text-foreground">
              {formatMessage({ id: "post_studio.header.selected_count", defaultMessage: "{count} selected" }, { count: selected.length })}
              <X className="size-3.5" aria-hidden />
              <span className="sr-only">{formatMessage({ id: "chat.selected_posts.clear", defaultMessage: "Clear selection" })}</span>
            </Button>
            <div className="ml-auto flex items-center gap-0.5">
              {actions && (
                <BarButton label={formatMessage({ id: "studio.media.add_to_message", defaultMessage: "Attach to message" })} testId="studio-media-bulk-attach" onClick={() => { attach(selected); clear(); }}>
                  <Paperclip className="size-4" aria-hidden />
                </BarButton>
              )}
              <BarButton label={formatMessage({ id: "chat.attach.download", defaultMessage: "Download" })} testId="studio-media-bulk-download" onClick={() => void download(selected)}>
                <Download className="size-4" aria-hidden />
              </BarButton>
              {actions && (
                <>
                  <BarButton
                    label={busy ? busyHint : formatMessage({ id: "chat.media.delete_from_chat", defaultMessage: "Delete from chat" })}
                    testId="studio-media-bulk-delete"
                    disabled={busy || deleting}
                    onClick={() => setFromChat(selected)}
                    danger
                  >
                    {deleting ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Trash2 className="size-4" aria-hidden />}
                  </BarButton>
                  <Button
                    variant="ghost"
                    size="xs"
                    disabled={busy || deleting}
                    onClick={() => setEverywhere(selected)}
                    data-testid="studio-media-bulk-delete-everywhere"
                    className="text-muted-foreground hover:text-block-text"
                  >
                    {formatMessage({ id: "chat.media.delete_everywhere", defaultMessage: "Delete everywhere" })}
                  </Button>
                </>
              )}
            </div>
          </>
        ) : (
          <>
            <div role="radiogroup" aria-label={formatMessage({ id: "studio.media.filter_label", defaultMessage: "Show" })} className="flex items-center gap-1">
              {filters.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="radio"
                  aria-checked={filter === item.id}
                  data-testid={`studio-media-filter-${item.id}`}
                  onClick={() => setFilter(item.id)}
                  className={cn(
                    "tap-target rounded-full px-2.5 py-1 text-xs transition-colors",
                    filter === item.id ? "bg-ink/10 text-ink" : "text-faint hover:text-ink",
                  )}
                >
                  {item.label}
                </button>
              ))}
            </div>
            {actions && shown.length > 1 && (
              <Button variant="ghost" size="xs" className="ml-auto text-muted-foreground hover:text-foreground" data-testid="studio-media-select-all" onClick={() => setPicked(shown.map((item) => item.photo.id))}>
                {formatMessage({ id: "studio.media.select_all", defaultMessage: "Select all" })}
              </Button>
            )}
          </>
        )}
      </div>

      {shown.length === 0 ? (
        <p className="py-8 text-center text-sm text-dim" data-testid="studio-media-none">
          {filter === "videos"
            ? formatMessage({ id: "studio.media.no_videos", defaultMessage: "No videos in this chat yet." })
            : formatMessage({ id: "studio.media.no_photos", defaultMessage: "No photos in this chat yet." })}
        </p>
      ) : (
        <ul className="grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-2" data-testid="studio-media-grid">
          {shown.map((item) => (
            <MediaTile
              key={item.photo.id}
              item={item}
              catalogue={catalogue}
              checked={picked.includes(item.photo.id)}
              selecting={selecting}
              busy={busy || deleting}
              actions={actions}
              addingElement={addAsElement.busy}
              onClick={(event) => {
                if (actions && (selecting || event.shiftKey || event.metaKey || event.ctrlKey)) toggle(item, event);
                else setViewing(item);
              }}
              onToggle={(event) => toggle(item, event)}
              onView={() => setViewing(item)}
              onAttach={() => attach([item])}
              onAddAsElement={() => void addAsElement.start({ chatPhotoId: item.photo.id })}
              onPutOnBackground={() => backdrop.start(item.photo)}
              onDownload={() => void download([item])}
              onDelete={() => void deleteFromChat([item])}
              onDeleteEverywhere={() => setEverywhere([item])}
            />
          ))}
        </ul>
      )}

      {viewing && <MediaViewer item={viewing} items={shown} busy={busy} actions={actions} catalogue={catalogue} onNavigate={setViewing} onClose={() => setViewing(null)} />}
      {actions && (
        <DeleteEverywhereDialog
          open={everywhere !== null}
          onOpenChange={(open) => { if (!open) setEverywhere(null); }}
          kind={everywhere?.every((item) => item.photo.video) ? "video" : "image"}
          ids={(everywhere ?? []).map((item) => item.photo.id)}
          onDelete={async (options) => {
            const items = everywhere ?? [];
            // A second pass (Delete anyway) takes only the files the first one left.
            const left = items.filter((item) => all.some((one) => one.photo.id === item.photo.id));
            await removeMany(options.force ? left : items, options);
            setPicked((now) => now.filter((id) => !items.some((item) => item.photo.id === id)));
          }}
        />
      )}
      <AlertDialog open={fromChat !== null} onOpenChange={(open) => { if (!open) setFromChat(null); }}>
        <AlertDialogContent data-testid="studio-media-delete-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>
              {formatMessage({ id: "studio.media.delete_title", defaultMessage: "Delete {count, plural, one {# file} other {# files}} from this chat?" }, { count: fromChat?.length ?? 0 })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {formatMessage({ id: "studio.media.delete_text", defaultMessage: "They leave this chat. Copies already on posts or in Media stay." })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{formatMessage({ id: "chat.media.delete_everywhere_cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
            <AlertDialogAction
              data-testid="studio-media-delete-confirm"
              variant="danger"
              onClick={() => { const items = fromChat ?? []; setFromChat(null); void deleteFromChat(items); }}
            >
              {formatMessage({ id: "chat.media.delete_from_chat", defaultMessage: "Delete from chat" })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {addAsElement.dialog}
      {backdrop.dialog}
    </div>
  );
}

function BarButton({ label, testId, onClick, disabled, danger, children }: {
  label: string;
  testId: string;
  onClick: () => void;
  disabled?: boolean;
  danger?: boolean;
  children: ReactNode;
}) {
  return (
    <Hint content={label}>
      <span>
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label={label}
          data-testid={testId}
          disabled={disabled}
          onClick={onClick}
          className={cn("text-muted-foreground", danger ? "hover:text-block-text" : "hover:text-foreground")}
        >
          {children}
        </Button>
      </span>
    </Hint>
  );
}

type VideoCatalogue = ReturnType<typeof useAiVideoGeneration>["catalogue"];

interface MediaTileProps {
  item: ChatMediaItem;
  catalogue: VideoCatalogue;
  checked: boolean;
  selecting: boolean;
  busy: boolean;
  actions?: StudioMediaActions;
  addingElement: boolean;
  onClick: (event: MouseEvent) => void;
  onToggle: (event?: MouseEvent) => void;
  onView: () => void;
  onAttach: () => void;
  onAddAsElement: () => void;
  onPutOnBackground: () => void;
  onDownload: () => void;
  onDelete: () => void;
  onDeleteEverywhere: () => void;
}

/** One file: square, its number on the corner; the tick and ⋯ show on hover (always on touch), the tick while selecting. */
function MediaTile({ item, catalogue, checked, selecting, busy, actions, addingElement, onClick, onToggle, onView, onAttach, onAddAsElement, onPutOnBackground, onDownload, onDelete, onDeleteEverywhere }: MediaTileProps) {
  const intl = useIntl();
  const { openUpgrade } = usePlanGate();
  const { formatMessage } = intl;
  const [hover, setHover] = useState(false);
  // The badge follows the clip itself: a play still loading or refused keeps the ▶ (as the library's tiles).
  const [clipPlaying, setClipPlaying] = useState(false);
  const { photo, card } = item;
  const name = fileName(photo, formatMessage);
    const edit = editOf(item, actions, catalogue);
  const writePost = writePostOf(item, actions, intl);
  // Recreate in 1080p on a clip below it: its card goes to the chat's end.
  const [upscaling, setUpscaling] = useState(false);
  const videoActions = actions?.video;
  const upscale = !!videoActions && !!photo.video && !!photo.url && canUpscale(photo.width, photo.height, card?.video?.model, catalogue);
  // Change video on any clip: the clip into the composer with a changer picked.
  const changeable = !!actions && !!photo.video && !!photo.url;
  const busyHint = formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" });
  return (
    <li
      className={cn(
        "group/tile @container/tile relative aspect-square overflow-hidden rounded-xl bg-muted ring-1 ring-inset ring-line2/70",
        checked && "ring-2 ring-spot-text",
      )}
      data-testid="studio-media-tile"
      data-media-id={photo.id}
      data-selected={checked || undefined}
      onPointerEnter={() => setHover(true)}
      onPointerLeave={() => setHover(false)}
    >
      <button
        type="button"
        onClick={onClick}
        aria-label={actions && selecting ? name : formatMessage({ id: "chat.attach.open", defaultMessage: "Open {photo}" }, { photo: name })}
        aria-pressed={selecting ? checked : undefined}
        className="absolute inset-0 block size-full cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
      >
        {photo.video && photo.url ? (
          item.posterUrl && !hover ? (
            // eslint-disable-next-line @next/next/no-img-element -- a made clip's stored still
            <img src={item.posterUrl} alt="" loading="lazy" className="size-full object-cover" />
          ) : (
            <MediaTileVideoFrame url={photo.url} durationSeconds={photo.seconds ?? null} playing={hover} onPlayingChange={setClipPlaying} className="size-full object-cover" />
          )
        ) : (
          // eslint-disable-next-line @next/next/no-img-element -- a chat photo from storage, shown as it is
          <img src={photo.url ?? undefined} alt={name} loading="lazy" className="size-full object-cover transition-[transform,filter] duration-300 ease-out group-hover/tile:scale-[1.03] group-hover/tile:brightness-105" />
        )}
      </button>
      <MediaNumber
        n={photo.n}
        video={!!photo.video}
        specs={mediaSpecs({
          width: photo.width, height: photo.height, video: !!photo.video,
          resolution: card?.video?.resolution ?? card?.resolution, aspect: card?.video?.aspect ?? card?.aspect,
        })}
        testId="studio-media-number"
        className="left-2 top-2"
      />
      {photo.video && <MediaVideoBadge seconds={photo.seconds} playing={clipPlaying} className="absolute bottom-2 left-2" />}
      {actions && (
        <MediaCheck
          checked={checked}
          visible={selecting}
          onClick={(event) => { event.preventDefault(); onToggle(event); }}
          label={formatMessage({ id: "studio.media.select_named", defaultMessage: "Select {name}" }, { name })}
          testId="studio-media-check"
        />
      )}
      <MediaRail>
        {actions && !selecting && (
          <MediaRailButton
            label={formatMessage({ id: "studio.media.add_to_message", defaultMessage: "Attach to message" })}
            testId="studio-media-quick-attach"
            onClick={onAttach}
          >
            <Paperclip className="size-4" aria-hidden />
          </MediaRailButton>
        )}
        <MediaResultMenu name={name} testId="studio-media-more">
          {actions && (
            <DropdownMenuItem data-testid="studio-media-attach" onSelect={onAttach}>
              <Paperclip className="size-4" aria-hidden />{formatMessage({ id: "studio.media.add_to_message", defaultMessage: "Attach to message" })}
            </DropdownMenuItem>
          )}
          {actions && (
            <DropdownMenuItem data-testid="studio-media-show-in-chat" onSelect={() => actions.showInChat(photo.id)}>
              <MessageSquareText className="size-4" aria-hidden />{formatMessage({ id: "studio.media.show_in_chat", defaultMessage: "Show in chat" })}
            </DropdownMenuItem>
          )}
          <DropdownMenuItem data-testid="studio-media-details" onSelect={onView}>
            <Info className="size-4" aria-hidden />
            {card
              ? photo.video
                ? formatMessage({ id: "ai_video.chat.details", defaultMessage: "Video details" })
                : formatMessage({ id: "chat.image.details", defaultMessage: "Image details" })
              : formatMessage({ id: "studio.media.open", defaultMessage: "Open" })}
          </DropdownMenuItem>
          {edit && (
            <DropdownMenuItem disabled={busy} data-testid="studio-media-edit" onSelect={edit}>
              <Pencil className="size-4" aria-hidden />{formatMessage({ id: "ai_image.edit", defaultMessage: "Edit" })}
            </DropdownMenuItem>
          )}
          {actions && !photo.video && (
            <DropdownMenuItem disabled={busy} data-testid="studio-media-make-video" onSelect={() => actions.compose(photoVideoFill(photo, intl))}>
              <Clapperboard className="size-4" aria-hidden />{formatMessage({ id: "chat.image.make_video", defaultMessage: "Make a video" })}
            </DropdownMenuItem>
          )}
          {upscale && (
            <DropdownMenuItem data-testid="studio-media-upscale" onSelect={() => { if (!openUpgrade("video_editing")) setUpscaling(true) }}>
              <RiHdLine className="size-4" aria-hidden />{formatMessage({ id: "ai_video.upscale.title", defaultMessage: "Recreate in 1080p" })}
            </DropdownMenuItem>
          )}
          {changeable && (
            <DropdownMenuItem disabled={busy} data-testid="studio-media-change" onSelect={() => { if (!openUpgrade("video_editing")) actions?.compose(changeVideoFill(photo, photo.seconds ?? null)) }}>
              <Brush className="size-4" aria-hidden />{formatMessage({ id: "ai_video.change.title", defaultMessage: "Change video" })}
            </DropdownMenuItem>
          )}
          {writePost && (
            <DropdownMenuItem disabled={busy} data-testid="studio-media-write-post" onSelect={writePost}>
              <MdOutlineEditCalendar className="size-4" aria-hidden />{formatMessage({ id: "chat.image.write_post", defaultMessage: "Write a post" })}
            </DropdownMenuItem>
          )}
          {actions && !photo.video && !photo.audio && (
            <DropdownMenuItem data-testid="studio-media-backdrop" onSelect={onPutOnBackground}>
              <Frame className="size-4" aria-hidden />{formatMessage({ id: "backdrop.action", defaultMessage: "Put on a background" })}
            </DropdownMenuItem>
          )}
          {actions && (
            <DropdownMenuItem disabled={addingElement} data-testid="studio-media-add-element" onSelect={onAddAsElement}>
              <ElementsIcon className="size-4" aria-hidden />{formatMessage({ id: "elements.add_as.action", defaultMessage: "Add as element" })}
            </DropdownMenuItem>
          )}
          <DropdownMenuItem data-testid="studio-media-download" onSelect={onDownload}>
            <Download className="size-4" aria-hidden />{formatMessage({ id: "chat.attach.download", defaultMessage: "Download" })}
          </DropdownMenuItem>
          {actions && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="destructive" disabled={busy} title={busy ? busyHint : undefined} data-testid="studio-media-delete" onSelect={onDelete}>
                <Trash2 className="size-4" aria-hidden />{formatMessage({ id: "chat.media.delete_from_chat", defaultMessage: "Delete from chat" })}
              </DropdownMenuItem>
              <DropdownMenuItem variant="destructive" disabled={busy} title={busy ? busyHint : undefined} data-testid="studio-media-delete-everywhere" onSelect={onDeleteEverywhere}>
                <Trash2 className="size-4" aria-hidden />{formatMessage({ id: "chat.media.delete_everywhere", defaultMessage: "Delete everywhere" })}
              </DropdownMenuItem>
            </>
          )}
        </MediaResultMenu>
      </MediaRail>
      {upscale && videoActions && (
        <UpscaleVideoDialog
          open={upscaling}
          onOpenChange={setUpscaling}
          video={{ kind: "chat_video", id: photo.id }}
          previewUrl={photo.url}
          sessionId={videoActions.sessionId}
          onStarted={() => { videoActions.reload(); showNewest(UPSCALE_LINE); }}
        />
      )}
    </li>
  );
}

/** Edit as its card's Edit does: a drawn image or made clip set up again in the composer; a sent photo to change. Cut clips have none. */
function editOf(item: ChatMediaItem, actions: StudioMediaActions | undefined, catalogue: VideoCatalogue): (() => void) | null {
  if (!actions) return null;
  const { card, photo, origin } = item;
  if (photo.video) {
    const video = card?.video;
    if (origin !== "ai" || !video || !actions.video?.edit) return null;
    const editVideo = actions.video.edit;
    return () => void editVideo(video, catalogue);
  }
  if (card) return () => actions.image.edit(card);
  return () => actions.compose({ source: "result_edit", editing: true, photos: [{ kind: "chat_photo", photo }] });
}

/** Write a post as its card's does: the words naming the file ("Write a post for photo 3"). */
function writePostOf(item: ChatMediaItem, actions: StudioMediaActions | undefined, intl: ReturnType<typeof useIntl>): (() => void) | null {
  if (!actions) return null;
  const { card, photo } = item;
  if (photo.video) {
    const video = card?.video;
    if (video) return () => actions.compose(videoWritePostFill(video, photo, intl));
    return () => actions.compose({ text: intl.formatMessage({ id: "chat.video.write_post_turn", defaultMessage: "Write a post for Video {n}" }, { n: photo.n }) });
  }
  if (card) return () => actions.image.writePost(card);
  return () => actions.compose({ text: intl.formatMessage({ id: "chat.image.write_post_turn", defaultMessage: "Write a post for photo {n}" }, { n: photo.n }) });
}

/** The file large: a made clip in its viewer (model, prompt, Edit), a drawn image with what made it, a sent file plain. */
function MediaViewer({ item, items, busy, actions, catalogue, onNavigate, onClose }: {
  item: ChatMediaItem;
  items: ChatMediaItem[];
  busy: boolean;
  actions?: StudioMediaActions;
  catalogue: VideoCatalogue;
  onNavigate: (item: ChatMediaItem) => void;
  onClose: () => void;
}) {
  const intl = useIntl();
  const models = useAiImageModels(!!item.card && !item.photo.video);
  const onDelete = actions ? async (photo: ChatPhoto) => { await actions.remove(photo); await actions.reload(); } : undefined;
  const video = item.photo.video ? item.card?.video : null;
  if (video) {
    const edit = item.origin === "ai" && actions?.video?.edit ? async () => { await actions.video?.edit?.(video, catalogue); } : undefined;
    return (
      <VideoViewerDialog
        video={video}
        name={fileName(item.photo, intl.formatMessage)}
        open
        onOpenChange={(open) => { if (!open) onClose(); }}
        catalogue={catalogue}
        actions={actions?.video}
        onEdit={edit}
        disabled={busy}
      />
    );
  }
  // Step through the tab's pictures and sent clips; a made clip opens its own viewer.
  const siblings = items.filter((one) => !(one.photo.video && one.card)).map((one) => one.photo);
  return (
    <ChatPhotoDialog
      photo={item.photo}
      onOpenChange={(open) => { if (!open) onClose(); }}
      onDelete={onDelete}
      deleteBlocked={busy}
      inLibrary={item.origin !== "upload"}
      generated={item.card ? imageCardDetails(item.card, models) : undefined}
      // A drawn image's card actions, as its card has them.
      extra={actions && item.card && (
        <>
          <ViewerMenuItem testId="image-viewer-edit" icon={<Pencil aria-hidden />} disabled={busy}
            onSelect={() => { const card = item.card; onClose(); if (card) actions.image.edit(card); }}
            label={intl.formatMessage({ id: "ai_image.edit", defaultMessage: "Edit" })} />
          <ViewerMenuItem testId="image-viewer-make-video" icon={<Clapperboard aria-hidden />} disabled={busy}
            onSelect={() => { onClose(); actions.compose(photoVideoFill(item.photo, intl)); }}
            label={intl.formatMessage({ id: "chat.image.make_video", defaultMessage: "Make a video" })} />
        </>
      )}
      siblings={item.card ? undefined : siblings}
      onNavigate={item.card ? undefined : (photo) => {
        const next = items.find((one) => one.photo.id === photo.id);
        if (next) onNavigate(next);
      }}
    />
  );
}
