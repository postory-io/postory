"use client";

import { useRef, type KeyboardEvent } from "react";
import { useIntl } from "react-intl";

import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { StatusDot, type StatusTone } from "@/components/studio/chassis";
import { cn } from "@/lib/utils";

import { accountHandle, type PostVersionState, type PostVersionView, type StudioAccountRef } from "./types";
import { Hint } from "@/components/ui/tooltip";
import { lineKey } from "@/lib/direction";

const STATE_TONE: Record<PostVersionState, StatusTone> = {
  draft: "idle",
  queued: "wait",
  scheduled: "wait",
  publishing: "run",
  published: "run",
  failed: "block",
};

export interface NetworkVersionTabsProps {
  versions: PostVersionView[];
  accounts: StudioAccountRef[];
  activeAccountId: string;
  /** With it, an "All" tab first (the shared text, as the composer's "All channels"), keyed by this id. */
  sharedId?: string;
  onActiveChange: (accountId: string) => void;
}

/**
 * One tab per network version of a post: the account's avatar with its
 * platform badge and a state dot (draft, queued, published, failed), and the
 * composer's accent dot on one with its own text. With `sharedId`, an "All" tab
 * comes first. Arrow keys move between them, like the composer's version picker.
 */
export function NetworkVersionTabs({ versions, accounts, activeAccountId, sharedId, onActiveChange }: NetworkVersionTabsProps) {
  const { formatMessage } = useIntl();
  const refs = useRef<Array<HTMLButtonElement | null>>([]);

  const stateLabel = (state: PostVersionState) => {
    switch (state) {
      case "queued":
        return formatMessage({ id: "studio.work.version_state_queued", defaultMessage: "queued" });
      case "scheduled":
        return formatMessage({ id: "studio.work.version_state_scheduled", defaultMessage: "scheduled" });
      case "publishing":
        return formatMessage({ id: "studio.work.version_state_publishing", defaultMessage: "publishing" });
      case "published":
        return formatMessage({ id: "studio.work.version_state_published", defaultMessage: "published" });
      case "failed":
        return formatMessage({ id: "studio.work.version_state_failed", defaultMessage: "failed" });
      default:
        return formatMessage({ id: "studio.work.version_state_draft", defaultMessage: "draft" });
    }
  };

  const order = [...(sharedId ? [sharedId] : []), ...versions.map((version) => version.accountId)];
  const offset = sharedId ? 1 : 0;
  const tabClass = (active: boolean) => cn(
    "relative inline-flex h-8 pointer-coarse:h-10 items-center gap-1.5 rounded-lg border px-1.5 pointer-coarse:px-2 transition-colors",
    active ? "border-spot-text bg-background" : "border-transparent hover:border-line2",
  );
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const last = order.length - 1;
    const next =
      lineKey(event.key) === "ArrowRight" ? (index === last ? 0 : index + 1)
        : lineKey(event.key) === "ArrowLeft" ? (index === 0 ? last : index - 1)
          : event.key === "Home" ? 0
            : event.key === "End" ? last
              : null;
    if (next === null) return;
    event.preventDefault();
    onActiveChange(order[next]);
    refs.current[next]?.focus();
  };

  return (
    <div
      role="tablist"
      aria-label={formatMessage({ id: "studio.work.versions_label", defaultMessage: "Versions by network" })}
      // Many accounts wrap onto another line, never past the card's edge.
      className="flex min-w-0 flex-wrap items-center gap-1"
    >
      {sharedId && (
        <button
          ref={(node) => { refs.current[0] = node; }}
          type="button"
          role="tab"
          aria-selected={activeAccountId === sharedId}
          tabIndex={activeAccountId === sharedId ? 0 : -1}
          data-testid="version-tab-all"
          onClick={() => onActiveChange(sharedId)}
          onKeyDown={(event) => onKeyDown(event, 0)}
          aria-label={formatMessage({ id: "composer.versions.all_channels", defaultMessage: "All channels" })}
          className={cn(tabClass(activeAccountId === sharedId), "min-w-8 justify-center px-2 text-xs font-medium text-ink")}
        >
          {formatMessage({ id: "posts.card.accounts_all", defaultMessage: "All" })}
        </button>
      )}
      {versions.map((version, versionIndex) => {
        const index = versionIndex + offset;
        const account = accounts.find((a) => a.id === version.accountId);
        const active = version.accountId === activeAccountId;
        return (
          <Hint key={version.accountId} content={accountHandle(account)}>
            <button
              ref={(node) => { refs.current[index] = node; }}
              type="button"
              role="tab"
              aria-selected={active}
              tabIndex={active ? 0 : -1}
              onClick={() => onActiveChange(version.accountId)}
              onKeyDown={(event) => onKeyDown(event, index)}
              aria-label={formatMessage(
                { id: "studio.work.version_tab_label", defaultMessage: "{handle} version, {state}" },
                { handle: accountHandle(account), state: stateLabel(version.state) },
              )}
              className={tabClass(active)}
            >
              <PlatformAvatar
                platform={account?.platform}
                avatarUrl={account?.platform_avatar_url}
                username={account?.platform_username}
                displayName={account?.platform_display_name}
                size={22}
              />
              <StatusDot tone={STATE_TONE[version.state]} pulse={version.state === "publishing"} />
              {version.custom && (
                <span
                  data-testid="version-tab-custom"
                  aria-label={formatMessage({ id: "composer.versions.custom", defaultMessage: "Custom text" })}
                  className="absolute right-0.5 top-0.5 size-1.5 rounded-full bg-accent"
                />
              )}
            </button>
          </Hint>
        );
      })}
    </div>
  );
}
