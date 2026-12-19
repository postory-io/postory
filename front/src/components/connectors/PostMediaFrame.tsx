"use client";

import { useState, type ComponentProps } from "react";
import Image from "next/image";
import { ImageOff } from "lucide-react";
import { useIntl } from "react-intl";

import { cn } from "@/lib/utils";

/**
 * What a saved post's media shows when the platform's CDN no longer serves it
 * (deleted post, expired signed URL, a hotlink refusal): a neutral tile the
 * size of the slot, instead of the browser's broken-image glyph or a dead
 * player.
 */
export function BrokenMediaTile({ className }: { className?: string }) {
  const intl = useIntl();
  const label = intl.formatMessage({
    id: "account_data.media_unavailable",
    defaultMessage: "Media unavailable",
  });
  return (
    <div
      role="img"
      aria-label={label}
      data-testid="post-media-unavailable"
      className={cn(
        "flex flex-col items-center justify-center gap-1.5 rounded-lg bg-muted text-muted-foreground",
        className,
      )}
    >
      <ImageOff className="size-5" aria-hidden />
      <span className="text-xs">{label}</span>
    </div>
  );
}

/** A `next/image` that turns into the tile when its source fails. */
export function MediaImage({
  fallbackClassName,
  alt,
  ...props
}: ComponentProps<typeof Image> & { fallbackClassName?: string }) {
  const [broken, setBroken] = useState(false);
  if (broken) return <BrokenMediaTile className={fallbackClassName} />;
  return <Image {...props} alt={alt} onError={() => setBroken(true)} />;
}
