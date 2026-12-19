"use client";

import { useState } from "react";
import Image from "next/image";
import { cn } from "@/lib/utils";

interface UserAvatarProps {
  src?: string | null;
  alt: string;
  initials: string;
  /** Pixel size of the square avatar (Tailwind size-8 = 32, size-9 = 36, size-16 = 64). */
  size?: 32 | 36 | 64;
  /** Classes for the initials fallback (background and text colour). */
  fallbackClassName?: string;
  className?: string;
}

/** Avatar image that falls back to initials when the URL is missing or fails to load
 *  (e.g. an external X CDN avatar that 404s after the user changed their picture). */
export function UserAvatar({
  src,
  alt,
  initials,
  size = 36,
  fallbackClassName = "bg-secondary text-secondary-foreground",
  className,
}: UserAvatarProps) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const sizeClass = size === 64 ? "size-16" : size === 32 ? "size-8" : "size-9";

  if (src && failedSrc !== src) {
    return (
      <Image
        src={src}
        alt={alt}
        width={size}
        height={size}
        onError={() => setFailedSrc(src)}
        className={cn(sizeClass, "rounded-full object-cover", className)}
      />
    );
  }
  return (
    <div
      className={cn(
        "flex items-center justify-center rounded-full",
        sizeClass,
        fallbackClassName,
        className
      )}
    >
      <span className={cn("font-semibold", size === 64 ? "text-2xl" : "text-sm")}>{initials}</span>
    </div>
  );
}
