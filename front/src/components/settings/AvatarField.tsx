"use client";

import { useId, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import { UserAvatar } from "@/components/layout/UserAvatar";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { useAuth } from "@/hooks/useAuth";
import { failedActionText } from "@/lib/apiErrorText";
import { ImageProcessingError, squareImage } from "@/lib/imageProcessing";
import { ALLOWED_IMAGE_TYPES } from "@/lib/mediaTypes";
import { removeAvatar, uploadAvatar } from "@/services/auth";

/** The server's own square (`AVATAR_SIDE`, back/app/services/user_avatar.py). */
const AVATAR_SIDE = 512;

/** The user's photo, saved as soon as a file is picked; only a photo they uploaded can be removed. */
export function AvatarField() {
  const intl = useIntl();
  const { formatMessage } = intl;
  const { user, refreshUser } = useAuth();
  const labelId = useId();
  const fileRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<"upload" | "remove" | null>(null);

  const run = async (kind: "upload" | "remove", act: () => Promise<unknown>, failed: string) => {
    setBusy(kind);
    try {
      await act();
      await refreshUser();
      toast.success(formatMessage({ id: "settings.general.profile_updated", defaultMessage: "Profile updated successfully." }));
    } catch (error) {
      toast.error(
        error instanceof ImageProcessingError
          ? formatMessage({ id: "api_error.unreadable_image", defaultMessage: "This image file is damaged or not a real image. Try exporting it again." })
          : failedActionText(error, intl, failed),
      );
    } finally {
      setBusy(null);
    }
  };

  const pick = (file: File | undefined) => {
    if (!file) return;
    if (!ALLOWED_IMAGE_TYPES.includes(file.type)) {
      toast.error(formatMessage({ id: "elements.images.types", defaultMessage: "Only JPEG, PNG, WebP and GIF images can be added" }));
      return;
    }
    void run(
      "upload",
      async () => uploadAvatar(await squareImage(file, AVATAR_SIDE)),
      formatMessage({ id: "settings.general.photo_save_failed", defaultMessage: "Couldn't save your photo. Try again." }),
    );
  };

  return (
    <div className="space-y-2">
      <Label asChild className="flex text-[11px] font-medium text-faint">
        <span id={labelId}>{formatMessage({ id: "settings.general.photo_label", defaultMessage: "Photo" })}</span>
      </Label>
      <div role="group" aria-labelledby={labelId} className="flex items-center gap-4">
        <UserAvatar
          src={user?.avatar_url}
          alt={user?.name || formatMessage({ id: "sidebar.user_avatar", defaultMessage: "User avatar" })}
          initials={(user?.name || user?.email || "U").charAt(0).toUpperCase()}
          size={64}
          className="shrink-0"
        />
        <input
          ref={fileRef}
          type="file"
          accept={ALLOWED_IMAGE_TYPES.join(",")}
          className="hidden"
          data-testid="avatar-input"
          tabIndex={-1}
          aria-hidden
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            pick(file);
          }}
        />
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" variant="outline" size="sm" disabled={busy !== null} onClick={() => fileRef.current?.click()} data-testid="avatar-upload">
            {busy === "upload" && <Loader2 className="size-4 animate-spin" aria-hidden />}
            {user?.avatar_url
              ? formatMessage({ id: "settings.general.photo_change", defaultMessage: "Change photo" })
              : formatMessage({ id: "settings.general.photo_upload", defaultMessage: "Upload photo" })}
          </Button>
          {user?.avatar_uploaded && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={busy !== null}
              onClick={() => void run("remove", removeAvatar, formatMessage({ id: "settings.general.photo_remove_failed", defaultMessage: "Couldn't remove your photo. Try again." }))}
              data-testid="avatar-remove"
            >
              {busy === "remove" && <Loader2 className="size-4 animate-spin" aria-hidden />}
              {formatMessage({ id: "skills.cover.remove", defaultMessage: "Remove" })}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
