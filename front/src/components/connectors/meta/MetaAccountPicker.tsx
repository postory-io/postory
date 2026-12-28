"use client";

import { useState } from "react";
import { useIntl } from "react-intl";
import { Check, ExternalLink, Loader2 } from "lucide-react";

import { PLATFORM_CONNECT_CONFIG } from "@/components/connectors/platformConnectConfig";
import { Button } from "@/components/ui/button";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal";
import { cn } from "@/lib/utils";
import type { MetaCandidate, MetaEmptyReason } from "@/services/metaConnect";
import type { MetaNetwork } from "@/components/connectors/meta/useMetaCallback";

/** 44 px targets on phones, the default height from `sm` (as the connect drawer's). */
const ROW_BUTTON = "h-11 sm:h-10";

const CREATE_PAGE_URL = "https://www.facebook.com/pages/create";

const LINK_OR_INSTAGRAM_LOGIN = {
  id: "connectors.meta.empty.no_instagram_body",
  defaultMessage:
    "Link your Instagram professional account to a Facebook Page (in the Page's settings, Linked accounts), then try again. Or connect with Instagram login — no Page needed.",
};

interface MetaAccountPickerProps {
  network: MetaNetwork;
  candidates: MetaCandidate[];
  emptyReason: MetaEmptyReason | null;
  busy: boolean;
  onSubmit: (ids: string[]) => void;
  onCancel: () => void;
  /** A fresh authorization for the same tile. */
  onRetry: () => void;
  /** Instagram through its own login, which needs no Facebook Page; absent where it is not set up. */
  onUseInstagramLogin?: () => void;
}

/**
 * What a Meta grant may connect: Facebook Pages (several), or one Instagram
 * account. An account already connected is marked and may be picked again —
 * that refreshes its connection. Nothing to pick says why and what to do.
 */
export function MetaAccountPicker({
  network,
  candidates,
  emptyReason,
  busy,
  onSubmit,
  onCancel,
  onRetry,
  onUseInstagramLogin,
}: MetaAccountPickerProps) {
  const intl = useIntl();
  const multiple = network === "facebook";
  // One candidate is the obvious pick; with several the user chooses.
  const [picked, setPicked] = useState<string[]>(() => (candidates.length === 1 ? [candidates[0].id] : []));

  const toggle = (id: string) =>
    setPicked((current) =>
      multiple ? (current.includes(id) ? current.filter((p) => p !== id) : [...current, id]) : [id],
    );

  const title = multiple
    ? intl.formatMessage({ id: "connectors.meta.picker.title_pages", defaultMessage: "Choose Facebook Pages" })
    : intl.formatMessage({ id: "connectors.meta.picker.title_instagram", defaultMessage: "Choose an Instagram account" });

  return (
    <ResponsiveModal open onOpenChange={(open) => !open && !busy && onCancel()}>
      <ResponsiveModalContent data-testid="meta-account-picker" data-network={network}>
        <ResponsiveModalHeader>
          <ResponsiveModalTitle>{title}</ResponsiveModalTitle>
          {candidates.length > 0 && (
            <ResponsiveModalDescription className="text-sm text-muted-foreground">
              {multiple
                ? intl.formatMessage({
                    id: "connectors.meta.picker.description_pages",
                    defaultMessage: "Pick the Pages to publish to.",
                  })
                : intl.formatMessage({
                    id: "connectors.meta.picker.description_instagram",
                    defaultMessage: "Pick the account to connect.",
                  })}
            </ResponsiveModalDescription>
          )}
        </ResponsiveModalHeader>

        {candidates.length === 0 ? (
          <MetaPickerEmpty
            reason={emptyReason}
            busy={busy}
            onCancel={onCancel}
            onRetry={onRetry}
            onUseInstagramLogin={onUseInstagramLogin}
          />
        ) : (
          <div className="mt-4 space-y-4">
            <ul
              role={multiple ? "group" : "radiogroup"}
              aria-label={title}
              className="max-h-[50dvh] space-y-2 overflow-y-auto"
            >
              {candidates.map((candidate) => {
                const on = picked.includes(candidate.id);
                const name = candidate.name || candidate.username || candidate.id;
                const meta = [
                  candidate.username ? `@${candidate.username}` : null,
                  candidate.page_name
                    ? intl.formatMessage(
                        { id: "connectors.meta.picker.page_name", defaultMessage: "Page: {name}" },
                        { name: candidate.page_name },
                      )
                    : null,
                ].filter(Boolean);
                return (
                  <li key={candidate.id}>
                    <button
                      type="button"
                      role={multiple ? "checkbox" : "radio"}
                      aria-checked={on}
                      data-testid="meta-candidate"
                      data-candidate-id={candidate.id}
                      disabled={busy}
                      onClick={() => toggle(candidate.id)}
                      className={cn(
                        "flex w-full min-w-0 items-center gap-3 rounded-xl border px-3 py-2.5 text-left transition-colors",
                        on ? "border-spot-text bg-spot-text/[0.06]" : "border-line2 hover:border-spot-text/40",
                      )}
                    >
                      <PlatformAvatar
                        platform={network}
                        avatarUrl={candidate.picture_url}
                        displayName={name}
                        username={candidate.username}
                        size={36}
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-ink">{name}</span>
                        {meta.length > 0 && (
                          <span className="block truncate text-xs text-muted-foreground">{meta.join(" · ")}</span>
                        )}
                      </span>
                      {candidate.already_connected && (
                        <span className="shrink-0 rounded-full bg-run-text/10 px-2 py-0.5 text-[11px] font-medium text-run-text">
                          {intl.formatMessage({ id: "connectors.meta.picker.connected", defaultMessage: "Connected" })}
                        </span>
                      )}
                      <span
                        aria-hidden
                        className={cn(
                          "flex size-5 shrink-0 items-center justify-center border",
                          multiple ? "rounded-[2px]" : "rounded-full",
                          on ? "border-spot-text bg-accent text-accent-foreground" : "border-input bg-card",
                        )}
                      >
                        {on && <Check className="size-3.5" strokeWidth={3} />}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
            <div className="flex flex-col-reverse gap-3 pt-2 sm:flex-row sm:justify-end">
              <Button variant="outline" className={ROW_BUTTON} onClick={onCancel} disabled={busy}>
                {intl.formatMessage({ id: "connectors.drawer.cancel", defaultMessage: "Cancel" })}
              </Button>
              <Button
                className={ROW_BUTTON}
                disabled={busy || picked.length === 0}
                onClick={() => onSubmit(picked)}
                data-testid="meta-picker-submit"
              >
                {busy && <Loader2 className="mr-1.5 size-4 animate-spin" />}
                {multiple
                  ? intl.formatMessage(
                      {
                        id: "connectors.meta.picker.connect_pages",
                        defaultMessage: "{count, plural, =0 {Connect} one {Connect # Page} other {Connect # Pages}}",
                      },
                      { count: picked.length },
                    )
                  : intl.formatMessage({ id: "connectors.meta.picker.connect", defaultMessage: "Connect" })}
              </Button>
            </div>
          </div>
        )}
      </ResponsiveModalContent>
    </ResponsiveModal>
  );
}

function MetaPickerEmpty({
  reason,
  busy,
  onCancel,
  onRetry,
  onUseInstagramLogin,
}: {
  reason: MetaEmptyReason | null;
  busy: boolean;
  onCancel: () => void;
  onRetry: () => void;
  onUseInstagramLogin?: () => void;
}) {
  const intl = useIntl();
  const tryAgain = (
    <Button className={ROW_BUTTON} variant={reason === "no_instagram_linked" && onUseInstagramLogin ? "outline" : "default"} onClick={onRetry} disabled={busy}>
      {intl.formatMessage({ id: "connectors.meta.try_again", defaultMessage: "Try again" })}
    </Button>
  );
  return (
    <div className="mt-4 space-y-4" data-testid="meta-picker-empty" data-reason={reason ?? "none"}>
      <div className="space-y-1.5">
        <p className="text-sm font-medium text-ink">
          {reason === "no_pages"
            ? intl.formatMessage({ id: "connectors.meta.empty.no_pages_title", defaultMessage: "No Facebook Pages found" })
            : reason === "no_instagram_linked"
              ? intl.formatMessage({
                  id: "connectors.meta.empty.no_instagram_title",
                  defaultMessage: "No Instagram account linked to your Pages",
                })
              : intl.formatMessage({ id: "connectors.meta.empty.none_title", defaultMessage: "Nothing to connect" })}
        </p>
        <p className="text-sm text-muted-foreground">
          {reason === "no_pages"
            ? intl.formatMessage({
                id: "connectors.meta.empty.no_pages_body",
                defaultMessage: "Create one or ask its admin for access, then try again.",
              })
            : reason === "no_instagram_linked"
              ? intl.formatMessage(onUseInstagramLogin ? LINK_OR_INSTAGRAM_LOGIN : PLATFORM_CONNECT_CONFIG.instagram.hint!)
              : intl.formatMessage({
                  id: "connectors.meta.empty.none_body",
                  defaultMessage: "Meta shared no account with Postory. Try again and keep every account selected.",
                })}
        </p>
      </div>
      <div className="flex flex-col-reverse gap-3 pt-2 sm:flex-row sm:flex-wrap sm:justify-end">
        <Button variant="outline" className={ROW_BUTTON} onClick={onCancel} disabled={busy}>
          {intl.formatMessage({ id: "connectors.meta.back", defaultMessage: "Back" })}
        </Button>
        {reason === "no_pages" && (
          <Button variant="outline" className={ROW_BUTTON} asChild>
            <a href={CREATE_PAGE_URL} target="_blank" rel="noopener noreferrer">
              <ExternalLink className="mr-1.5 size-4" />
              {intl.formatMessage({ id: "connectors.meta.empty.create_page", defaultMessage: "Create a Page" })}
            </a>
          </Button>
        )}
        {tryAgain}
        {reason === "no_instagram_linked" && onUseInstagramLogin && (
          <Button className={ROW_BUTTON} onClick={onUseInstagramLogin} disabled={busy}>
            {intl.formatMessage({ id: "connectors.meta.empty.use_instagram_login", defaultMessage: "Use Instagram login" })}
          </Button>
        )}
      </div>
    </div>
  );
}
