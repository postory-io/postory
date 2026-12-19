"use client";

import { useEffect, useId, useRef, useState } from "react";
import { ImagePlus, Images, Loader2, RotateCcw, Smartphone, X } from "lucide-react";
import { useIntl } from "react-intl";

import { MediaLibraryDialog } from "@/components/media/MediaLibraryDialog";
import type { useLibraryUploads } from "@/components/media/useLibraryUploads";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Label } from "@/components/ui/label";
import { ALLOWED_IMAGE_TYPES } from "@/lib/mediaTypes";
import { cn } from "@/lib/utils";
import type { MediaAsset } from "@/services/mediaLibrary";
import type { Skill } from "@/types/skill";

import { SkillCover } from "./SkillCover";

interface SkillCoverFieldProps {
  /** The skill as the form holds it: its own cover when `coverUrl` is set, else its default or drawn one. */
  skill: Pick<Skill, "slug" | "name" | "isDefault" | "coverUrl">;
  uploads: ReturnType<typeof useLibraryUploads>;
  onPicked: (asset: MediaAsset) => void;
  onRemove: () => void;
  /** The server's refusal of the picture. */
  error?: string | null;
  disabled?: boolean;
}

/**
 * A skill's cover: how it looks on its card, and the user's own picture for it —
 * from the device (into Media; a drop too) or from Media — replaced or removed.
 */
export function SkillCoverField({ skill, uploads, onPicked, onRemove, error, disabled }: SkillCoverFieldProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const labelId = useId();
  const fileRef = useRef<HTMLInputElement>(null);
  const pickRef = useRef<HTMLButtonElement>(null);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  const pending = uploads.items.find((item) => item.status === "queued" || item.status === "uploading");
  const failed = uploads.items.filter((item) => item.status === "failed");
  const hasOwn = !!skill.coverUrl;

  const onlyImages = formatMessage({ id: "elements.images.types", defaultMessage: "Only JPEG, PNG, WebP and GIF images can be added" });

  // Media closed or an upload ended: what held the focus is gone with it.
  const uploading = !!pending;
  const before = useRef({ libraryOpen, uploading });
  useEffect(() => {
    const was = before.current;
    before.current = { libraryOpen, uploading };
    if (libraryOpen || (was.libraryOpen === libraryOpen && was.uploading === uploading)) return;
    const timer = setTimeout(() => {
      const active = document.activeElement;
      if (active && active !== document.body && active.getAttribute("role") !== "dialog") return;
      pickRef.current?.focus();
    }, 100);
    return () => clearTimeout(timer);
  }, [libraryOpen, uploading]);

  const keepFocus = () => window.requestAnimationFrame(() => pickRef.current?.focus());

  const addFile = (file: File | undefined) => {
    if (!file || pending || disabled) return;
    if (!ALLOWED_IMAGE_TYPES.includes(file.type)) {
      setNotice(onlyImages);
      return;
    }
    setNotice(null);
    failed.forEach((item) => uploads.remove(item.key));
    uploads.add([file], null);
  };

  return (
    <div className="space-y-2" data-testid="skill-cover-field">
      <input
        ref={fileRef}
        type="file"
        accept={ALLOWED_IMAGE_TYPES.join(",")}
        className="hidden"
        data-testid="skill-cover-input"
        tabIndex={-1}
        aria-hidden
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          addFile(file);
        }}
      />
      <Label asChild>
        <span id={labelId}>{formatMessage({ id: "skills.cover.label", defaultMessage: "Cover" })}</span>
      </Label>
      <div
        role="group"
        aria-labelledby={labelId}
        className={cn("flex items-center gap-4 rounded-xl", dragging && "ring-2 ring-ring")}
        onDragOver={(event) => {
          if (!event.dataTransfer.types.includes("Files")) return;
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false);
        }}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          addFile(event.dataTransfer.files[0]);
        }}
      >
        <div className="relative w-40 shrink-0 overflow-hidden rounded-lg border border-line2">
          <SkillCover skill={skill} sizes="160px" className="aspect-[16/9] w-full" />
          {pending && (
            <div className="absolute inset-0 flex items-center justify-center gap-2 bg-card/85 text-xs text-ink" data-testid="skill-cover-uploading">
              <Loader2 className="size-4 animate-spin" aria-hidden />
              <span
                role="progressbar"
                aria-valuenow={pending.progress}
                aria-label={formatMessage({ id: "chat.attach.uploading", defaultMessage: "Uploading {percent}%" }, { percent: pending.progress })}
                className="tabular-nums"
              >
                {intl.formatNumber(pending.progress / 100, { style: "percent" })}
              </span>
            </div>
          )}
        </div>
        <div className="flex min-w-0 flex-wrap gap-2">
          <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <Button
                ref={pickRef}
                type="button"
                variant="outline"
                size="sm"
                disabled={uploading || disabled}
                aria-label={hasOwn
                  ? formatMessage({ id: "skills.cover.replace_named", defaultMessage: "Replace cover" })
                  : formatMessage({ id: "skills.cover.add", defaultMessage: "Add cover" })}
                data-testid="skill-cover-pick"
              >
                <ImagePlus className="size-4" aria-hidden />
                {hasOwn
                  ? formatMessage({ id: "skills.cover.replace", defaultMessage: "Replace" })
                  : formatMessage({ id: "skills.cover.add", defaultMessage: "Add cover" })}
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start">
              <DropdownMenuItem data-testid="skill-cover-device" onSelect={() => fileRef.current?.click()}>
                <Smartphone className="size-4" aria-hidden />
                {formatMessage({ id: "chat.attach.from_device", defaultMessage: "From device" })}
              </DropdownMenuItem>
              <DropdownMenuItem data-testid="skill-cover-library" onSelect={() => setLibraryOpen(true)}>
                <Images className="size-4" aria-hidden />
                {formatMessage({ id: "chat.attach.from_library", defaultMessage: "From library" })}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          {pending ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                uploads.cancel(pending.key);
                keepFocus();
              }}
              aria-label={formatMessage({ id: "elements.images.cancel", defaultMessage: "Cancel upload of {name}" }, { name: pending.name })}
              data-testid="skill-cover-cancel"
            >
              <X className="size-4" aria-hidden />
              {formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
            </Button>
          ) : hasOwn && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={disabled}
              onClick={() => {
                setNotice(null);
                onRemove();
                keepFocus();
              }}
              aria-label={formatMessage({ id: "skills.cover.remove_named", defaultMessage: "Remove cover" })}
              data-testid="skill-cover-remove"
            >
              <X className="size-4" aria-hidden />
              {formatMessage({ id: "skills.cover.remove", defaultMessage: "Remove" })}
            </Button>
          )}
        </div>
      </div>
      {(error || notice || failed.length > 0) && (
        <ul className="space-y-1 text-xs text-block-text" role="alert" data-testid="skill-cover-error">
          {error && <li>{error}</li>}
          {notice && <li>{notice}</li>}
          {failed.map((item) => (
            <li key={item.key} className="flex flex-wrap items-center gap-x-3">
              <span className="min-w-0 [overflow-wrap:anywhere]">{item.error}</span>
              {item.retryable && (
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => {
                    uploads.retry(item.key);
                    keepFocus();
                  }}
                  className="inline-flex cursor-pointer items-center gap-1 rounded font-medium text-ink outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <RotateCcw className="size-3" aria-hidden />
                  {formatMessage({ id: "chat.attach.retry", defaultMessage: "Retry" })}
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  uploads.remove(item.key);
                  keepFocus();
                }}
                className="cursor-pointer rounded font-medium text-ink outline-none hover:underline focus-visible:ring-2 focus-visible:ring-ring"
              >
                {formatMessage({ id: "elements.images.dismiss", defaultMessage: "Dismiss" })}
              </button>
            </li>
          ))}
        </ul>
      )}
      {libraryOpen && (
        <MediaLibraryDialog
          open
          onOpenChange={setLibraryOpen}
          maxSelect={1}
          refusePick={(picked, next) => next.media_type !== "image"
            ? formatMessage({ id: "elements.images.no_video", defaultMessage: "Only images can be added" })
            : null}
          onPicked={(assets) => {
            setNotice(null);
            failed.forEach((item) => uploads.remove(item.key));
            if (assets[0]) onPicked(assets[0]);
          }}
        />
      )}
    </div>
  );
}
