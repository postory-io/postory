"use client";

import { VideoPlayer } from "@/components/ui/video-player";
import { useRef } from "react";
import { ChevronLeft, ChevronRight, ImageIcon } from "lucide-react";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";

import type { FileItem } from "./tiktokReview";

interface TikTokMediaProps {
  files: FileItem[];
  /** Photos: the cover's index. Video: the cover frame, in seconds. */
  cover: number;
  /** Video: show the cover frame chooser (direct posts only). */
  frameChooser: boolean;
  onMove: (index: number, by: -1 | 1) => void;
  onCover: (value: number) => void;
}

/** What TikTok will get: the video with its cover frame, or the photos in order with their cover. */
export function TikTokMedia({ files, cover, frameChooser, onMove, onCover }: TikTokMediaProps) {
  const intl = useIntl();
  const player = useRef<HTMLVideoElement>(null);
  const grid = useRef<HTMLDivElement>(null);
  const first = files[0];
  if (!first) return null;

  if (first.type === "video") {
    const length = first.duration ?? 0;
    const setFrame = (seconds: number) => {
      const value = Math.min(Math.max(0, Number.isFinite(seconds) ? seconds : 0), length);
      onCover(value);
      if (player.current) player.current.currentTime = value;
    };
    return (
      <div className="space-y-4">
        <VideoPlayer
          ref={player}
          controls
          preload="metadata"
          src={first.url}
          className="max-h-[28rem] w-full rounded-xl bg-black object-contain"
        />
        {frameChooser && (
          <div className="space-y-2">
            <Label htmlFor="tiktok-cover-frame">
              {intl.formatMessage({ id: "tiktok.review.frame", defaultMessage: "Cover frame (seconds)" })}
            </Label>
            <div className="flex flex-wrap items-center gap-2">
              <Input
                id="tiktok-cover-frame"
                type="number"
                inputMode="decimal"
                min={0}
                max={length}
                step={0.1}
                value={cover}
                onChange={(event) => setFrame(Number(event.target.value))}
                className="h-9 w-28 px-3"
              />
              <span className="text-sm text-muted-foreground">
                {intl.formatMessage(
                  { id: "tiktok.review.frame_of", defaultMessage: "of {length} s" },
                  { length: Math.floor(length * 10) / 10 },
                )}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!length}
                onClick={() => setFrame(player.current?.currentTime ?? 0)}
              >
                <ImageIcon aria-hidden="true" />
                {intl.formatMessage({ id: "tiktok.review.frame_use", defaultMessage: "Use current frame" })}
              </Button>
            </div>
          </div>
        )}
      </div>
    );
  }

  const several = files.length > 1;
  // A moved photo keeps the keyboard on its own button at its new place.
  const move = (index: number, by: -1 | 1) => {
    const id = files[index].id;
    onMove(index, by);
    requestAnimationFrame(() => {
      const next = grid.current?.querySelector<HTMLButtonElement>(`[data-move="${id}:${by}"]:not(:disabled)`)
        ?? grid.current?.querySelector<HTMLButtonElement>(`[data-move="${id}:${-by}"]`);
      next?.focus();
    });
  };
  return (
    <div ref={grid} className="grid grid-cols-2 gap-3 sm:grid-cols-3">
      {files.map((file, index) => {
        const isCover = index === cover;
        const position = { n: index + 1 };
        return (
          <div
            key={file.id}
            className={cn(
              "flex min-w-0 flex-col gap-2 rounded-xl border p-2",
              isCover ? "border-spot-text" : "border-line2",
            )}
          >
            <div className="relative">
              <img
                alt={file.name}
                src={file.url}
                width={240}
                height={240}
                className="aspect-square w-full rounded-lg bg-muted object-contain"
              />
              {several && (
                <span className="absolute top-1.5 left-1.5 rounded-md bg-background/90 px-1.5 text-xs font-medium tabular-nums">
                  {index + 1}
                </span>
              )}
              {isCover && (
                <span className="absolute top-1.5 right-1.5 rounded-md bg-spot px-1.5 text-xs font-medium text-spot-ink">
                  {intl.formatMessage({ id: "tiktok.review.cover", defaultMessage: "Cover" })}
                </span>
              )}
            </div>
            {several && (
              <div className="flex items-center gap-1">
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  data-move={`${file.id}:-1`}
                  disabled={index === 0}
                  aria-label={intl.formatMessage(
                    { id: "tiktok.review.move_earlier", defaultMessage: "Move photo {n} earlier" }, position,
                  )}
                  onClick={() => move(index, -1)}
                >
                  <ChevronLeft />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  data-move={`${file.id}:1`}
                  disabled={index === files.length - 1}
                  aria-label={intl.formatMessage(
                    { id: "tiktok.review.move_later", defaultMessage: "Move photo {n} later" }, position,
                  )}
                  onClick={() => move(index, 1)}
                >
                  <ChevronRight />
                </Button>
                <Button
                  type="button"
                  variant={isCover ? "secondary" : "outline"}
                  size="xs"
                  className="ml-auto"
                  aria-pressed={isCover}
                  aria-label={intl.formatMessage(
                    { id: "tiktok.review.cover_photo", defaultMessage: "Use photo {n} as cover" }, position,
                  )}
                  onClick={() => onCover(index)}
                >
                  {intl.formatMessage({ id: "tiktok.review.cover", defaultMessage: "Cover" })}
                </Button>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
