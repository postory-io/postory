"use client";

import { MoreHorizontal, Pause, Play } from "lucide-react";
import { type MouseEvent, type ReactNode, type Ref } from "react";
import { useIntl } from "react-intl";

import { formatDuration } from "@/components/post/media/mediaLayout";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Hint } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { type MediaSpecs } from "./mediaSpecs";

/**
 * A made picture or clip in the chat: the media alone, large, nothing under it — its number on the top-left corner as
 * the files' tiles have it, and on the top-right a column of round icons (Write a post, Make a video, Edit…, the ⋯ menu
 * last), each named in a tooltip; model, size and cost in its details. "…"
 * (Grok's viewer).
 */
export const MEDIA_RESULT_CLASS = "my-3 flex max-w-full flex-col gap-2 text-ink outline-none";
/** The media's own box: rounded, a hairline ring, the overlay controls inside it. */
export const MEDIA_ART_CLASS = "group/media relative w-full overflow-hidden rounded-2xl bg-panel ring-1 ring-inset ring-line2/70";
/** One round glass icon on the media. */
export const MEDIA_RAIL_BUTTON = "size-9 rounded-full border-0 bg-black/55 text-white shadow-none backdrop-blur-sm hover:bg-black/75 hover:text-white focus-visible:ring-2 focus-visible:ring-white/80 disabled:opacity-50 aria-disabled:opacity-50 [@media(hover:none)]:size-10 @max-[11rem]/tile:size-8";

/** Shown on hover, on keyboard focus (never the focus a mouse click leaves: it kept the icons over a playing clip) and
 * on a touch screen, where nothing hovers. */
const ON_HOVER = "group-hover/media:opacity-100 group-hover/tile:opacity-100 group-focus-visible/tile:opacity-100 group-has-[:focus-visible]/media:opacity-100 group-has-[:focus-visible]/tile:opacity-100 [@media(hover:none)]:opacity-100";

/** The chat number ("5" for Photo 5 / Video 5) on the media's corner, as every file tile shows it. */
const MEDIA_CHIP = "flex h-6 items-center rounded-full bg-black/60 text-xs font-semibold leading-none text-white tabular-nums backdrop-blur-sm";

/** The file's number on its corner, hovered its chat name ("Photo 3", "Video 6") — the name a message refers to it
 * by; and, while the media is hovered, what it is beside it: its quality and its shape ("720p", "16:9"). */
export function MediaNumber({ n, video, specs, testId, className }: {
  n: number | null | undefined;
  video?: boolean;
  specs?: MediaSpecs;
  testId: string;
  className?: string;
}) {
  const intl = useIntl();
  if (!n) return null;
  const name = video
    ? intl.formatMessage({ id: "chat.attach.video_n", defaultMessage: "Video {n}" }, { n })
    : intl.formatMessage({ id: "chat.attach.photo_n", defaultMessage: "Photo {n}" }, { n });
  const facts = [specs?.quality, specs?.aspect].filter(Boolean);
  return (
    // Gone while the clip under it plays untouched (`VideoPlayer`'s data-video-quiet), as the rail is.
    <div className={cn("pointer-events-none absolute left-2.5 top-2.5 z-10 flex items-center gap-1 transition-opacity group-has-[[data-video-quiet]]/media:opacity-0", className)}>
      <Hint content={name} side="bottom" align="start">
        <span aria-hidden data-testid={testId} className={cn(MEDIA_CHIP, "pointer-events-auto min-w-6 cursor-default justify-center px-1.5")}>
          {n}
        </span>
      </Hint>
      {facts.length > 0 && (
        // Hovered only, like the rail; always on a touch screen, where nothing hovers.
        <span data-testid={`${testId}-specs`} className={cn(MEDIA_CHIP, "px-2 font-medium opacity-0 transition-opacity", ON_HOVER)}>
          {facts.join(" · ")}
        </span>
      )}
    </div>
  );
}

/**
 * The media's actions down its top-right corner: shown on hover, on keyboard focus, while a menu of it is open, and
 * always on a touch screen (no hover there) — on a chat card (`group/media`) and on a file tile (`group/tile`, the
 * Media tab's and the library's) alike; `pinned` keeps it shown (a delete running). On a narrow tile
 * (`@container/tile`) its icons shrink. While a clip under it plays untouched it goes ("…"),
 * unless the pointer, the keyboard or an open menu is on it.
 */
export function MediaRail({ children, pinned = false }: { children: ReactNode; pinned?: boolean }) {
  return (
    <div className={cn(
      "absolute right-2.5 top-2.5 z-10 flex flex-col items-center gap-1.5 transition-opacity has-[[data-state=open]]:opacity-100",
      ON_HOVER,
      pinned ? "opacity-100" : "opacity-0",
      "group-has-[[data-video-quiet]]/media:not-hover:not-has-[:focus-visible]:not-has-[[data-state=open]]:opacity-0! [@media(hover:none)]:group-has-[[data-video-quiet]]/media:pointer-events-none",
    )}>
      {children}
    </div>
  );
}

/**
 * The tick of a file tile, on its bottom-right corner: shown on hover or focus, always while one is ticked
 * (`visible`) and on a touch screen. The Media tab's and the library's alike.
 */
export function MediaCheck({ checked, visible, label, testId, onCheckedChange, onClick, onMouseDown }: {
  checked: boolean;
  /** Something on the page is ticked: every tick stays shown. */
  visible: boolean;
  label: string;
  testId?: string;
  onCheckedChange?: (checked: boolean) => void;
  onClick?: (event: MouseEvent<HTMLButtonElement>) => void;
  onMouseDown?: (event: MouseEvent<HTMLButtonElement>) => void;
}) {
  return (
    <span className={cn(
      "absolute bottom-2 right-2 z-10 flex transition-opacity",
      visible || checked ? "opacity-100" : cn("opacity-0", ON_HOVER),
    )}>
      <Checkbox
        checked={checked}
        onCheckedChange={onCheckedChange ? (next) => onCheckedChange(next === true) : undefined}
        onClick={onClick}
        onMouseDown={onMouseDown}
        aria-label={label}
        data-testid={testId}
        // A finger's target is 44px, past the box's own edge.
        className="relative size-5 border-white bg-black/30 shadow-[0_1px_3px_rgb(0_0_0/0.5)] data-[state=checked]:border-spot-text pointer-coarse:before:absolute pointer-coarse:before:-inset-3 pointer-coarse:before:content-['']"
      />
    </span>
  );
}

/**
 * A clip tile's small badge on its bottom-left corner: ▶ (⏸ while it plays under the mouse) and its length. The
 * Media tab's and the library's alike; the length is absent while unknown.
 */
export function MediaVideoBadge({ seconds, playing, testId = "media-tile-video-state", className }: {
  seconds?: number | null;
  playing: boolean;
  testId?: string;
  className?: string;
}) {
  const Icon = playing ? Pause : Play;
  return (
    <span data-testid={testId} data-state={playing ? "playing" : "paused"} className={cn(MEDIA_CHIP, "pointer-events-none min-w-6 justify-center gap-1", seconds ? "px-2" : "", className)}>
      <Icon aria-hidden className="size-3 fill-current" />
      {seconds ? <span data-testid="media-tile-duration" className="text-[11px] tabular-nums">{formatDuration(seconds)}</span> : null}
    </span>
  );
}

/** One action on the rail: its icon, its words in the tooltip and as its name. */
export function MediaRailButton({ label, ariaLabel, testId, onClick, disabled, children }: {
  label: string;
  /** Its accessible name when longer than the tooltip's words ("Delete beach.jpg from your library"). */
  ariaLabel?: string;
  testId: string;
  onClick: () => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  return (
    <Hint content={label} side="left">
      <Button type="button" variant="ghost" size="icon" className={MEDIA_RAIL_BUTTON} disabled={disabled} aria-label={ariaLabel ?? label} data-testid={testId} onClick={onClick}>
        {children}
      </Button>
    </Hint>
  );
}

/** Under the media, only when it says something: where it is (on post 2, replaced, left in the chat and why). */
export function MediaWhere({ children, testId }: { children: ReactNode; testId: string }) {
  if (!children) return null;
  return <p className="text-xs leading-relaxed text-dim [overflow-wrap:anywhere]" data-testid={testId}>{children}</p>;
}

/**
 * The ⋯ menu, the rail's last icon. Radix supplies keyboard navigation and returns focus to the trigger.
 */
export function MediaResultMenu({ name, testId, children, triggerRef }: { name: string; testId: string; children: ReactNode; triggerRef?: Ref<HTMLButtonElement> }) {
  const intl = useIntl();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          ref={triggerRef}
          type="button"
          variant="ghost"
          size="icon"
          className={MEDIA_RAIL_BUTTON}
          data-testid={testId}
          aria-label={intl.formatMessage({ id: "chat.media.more_actions", defaultMessage: "More actions for {name}" }, { name })}
        >
          <MoreHorizontal className="size-4" aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="left" align="start" className="min-w-48 [&_[role=menuitem]]:min-h-11 [&_[role=menuitem]]:gap-2" onCloseAutoFocus={(event) => {
        // A selected action may have opened a viewer: let its focus scope take over.
        if (document.querySelector('[role="dialog"][data-state="open"]')) event.preventDefault();
      }}>
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** A viewer opened from a menu cannot return to its transient, unmounted item. */
export function restoreMediaFocus(event: Event, opener: HTMLElement | null, fallback: HTMLElement | null) {
  const target = opener?.isConnected ? opener : fallback;
  if (!target?.isConnected) return;
  event.preventDefault();
  target.focus({ preventScroll: true });
}
