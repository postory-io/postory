"use client";

import Link from "next/link";
import { useIntl, type MessageDescriptor } from "react-intl";

import { CLOUD_SETTINGS, CloudOfferLines, OwnNetworkAppsNote, useCloudOffer } from "@/components/cloudLink/CloudOfferCards";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { PLATFORM_CONNECT_CONFIG } from "@/components/connectors/platformConnectConfig";
import { connectKeyPlatform, type ConnectKey } from "@/lib/connectablePlatforms";
import { platformName } from "@/lib/platformNames";

/** A tile's short prerequisite where its config has no `tileTag`; the drawer says it in full (`hint`). */
const TILE_NOTES: Partial<Record<ConnectKey, MessageDescriptor>> = {
  linkedin: { id: "accounts.add.note.linkedin", defaultMessage: "Personal profile" },
  mastodon: { id: "accounts.add.note.mastodon", defaultMessage: "Any server" },
  telegram: { id: "accounts.add.note.telegram", defaultMessage: "Channels and groups" },
  discord: { id: "accounts.add.note.discord", defaultMessage: "A server you manage" },
  snapchat: { id: "accounts.add.note.snapchat", defaultMessage: "Public Profile" },
  google_business: { id: "accounts.add.note.google_business", defaultMessage: "Verified profile" },
};

interface AddChannelDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The networks this user may connect (their catalog), in the grid's order. */
  keys: readonly ConnectKey[];
  /** Starts that network's connect flow — the page's own gate (plan cap, read-only) runs first. */
  onPick: (key: ConnectKey) => void;
  /** A heading for where it opens from (the chat: "Connect a channel to publish from the chat"); else "Add channel". */
  title?: string;
}

/**
 * The one channel picker, everywhere ("…"):
 * every network as a tile — Settings → Channels, and through
 * `ConnectAccountsModal` the Calendar, Home, onboarding and the chat.
 */
export function AddChannelDialog({ open, onOpenChange, keys, onPick, title }: AddChannelDialogProps) {
  const intl = useIntl();
  // A copy people run themselves: the networks it connects only through Postory Cloud, greyed after the rest.
  const cloudOffer = useCloudOffer();
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* Only the tiles scroll: the title and the close button stay in view on a phone. The list's 4px of room
          on every side keeps a focused tile's outline whole (its top edge was cut). */}
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] flex-col sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="font-display text-xl font-title tracking-[-0.02em]">
            {title ?? intl.formatMessage({ id: "accounts.grid.add_button", defaultMessage: "Add channel" })}
          </DialogTitle>
          <DialogDescription>
            {intl.formatMessage({ id: "accounts.add.description", defaultMessage: "Pick a network to connect." })}
          </DialogDescription>
        </DialogHeader>
        <ul
          className="-m-1 grid min-h-0 grid-cols-2 gap-2.5 overflow-y-auto p-1 sm:grid-cols-3"
          data-testid="add-account-menu"
        >
          {keys.map((key) => {
            const config = PLATFORM_CONNECT_CONFIG[key];
            // LinkedIn is named just "LinkedIn"; its note says it is a personal profile.
            const name = key === "linkedin" ? config.label : (config.standaloneLabel ?? config.label);
            const note = config.tileTag ?? TILE_NOTES[key];
            return (
              <li key={key} className="min-w-0">
                <button
                  type="button"
                  data-testid={`add-account-${key}`}
                  onClick={() => {
                    onPick(key);
                    onOpenChange(false);
                  }}
                  className="flex h-full min-h-28 w-full min-w-0 flex-col items-center justify-center gap-2.5 rounded-2xl border border-line2 bg-background px-3 py-4 text-center transition-colors hover:border-spot-text hover:bg-spot-text/[0.04] focus-visible:outline-2 focus-visible:outline-spot-text"
                >
                  <PlatformBadge platform={connectKeyPlatform(key)} size={40} />
                  <span className="block min-w-0">
                    <span className="block font-display text-[15px] font-title tracking-[-0.01em] text-ink">
                      {name}
                    </span>
                    {note && (
                      <span className="mt-0.5 block text-sm text-dim">{intl.formatMessage(note)}</span>
                    )}
                  </span>
                </button>
              </li>
            );
          })}
          {cloudOffer?.networks.map((platform) => (
            <li key={`cloud:${platform}`} className="min-w-0">
              <Link
                href={CLOUD_SETTINGS}
                data-testid={`add-account-cloud-${platform}`}
                onClick={() => onOpenChange(false)}
                className="flex h-full min-h-28 w-full min-w-0 flex-col items-center justify-center gap-2.5 rounded-2xl border border-dashed border-line2 px-3 py-4 text-center transition-colors hover:border-spot-text hover:bg-spot-text/[0.04] focus-visible:outline-2 focus-visible:outline-spot-text"
              >
                <PlatformBadge platform={platform} size={40} className="opacity-45 grayscale" />
                <span className="block min-w-0">
                  <span className="block font-display text-[15px] font-title tracking-[-0.01em] text-dim">
                    {platformName(platform)}
                  </span>
                  <CloudOfferLines offer={cloudOffer} className="mt-0.5" />
                </span>
              </Link>
            </li>
          ))}
        </ul>
        <OwnNetworkAppsNote />
      </DialogContent>
    </Dialog>
  );
}
