"use client";

import Link from "next/link";
import { useIntl } from "react-intl";

import { PlatformBadge } from "@/components/ui/platform-badge";
import { OWN_NETWORK_APPS } from "@/edition/networkApps";
import { useNetworks } from "@/contexts/NetworksContext";
import { platformName } from "@/lib/platformNames";
import { cn } from "@/lib/utils";
import type { CloudOffer } from "@/types/cloudOffer";

/** Where a copy is linked to Postory Cloud. */
export const CLOUD_SETTINGS = "/settings/cloud";

/**
 * In a copy people run themselves, for a user not linked to Postory Cloud: the networks it has no app for that
 * linking it would let them connect (`cloud_offer` of `GET /api/networks`); null where there is none (the cloud
 * itself, a linked copy, a cloud that takes no copies or can't be reached).
 */
export function useCloudOffer(): CloudOffer | null {
  const offer = useNetworks()?.cloud_offer;
  return offer && offer.networks.length > 0 ? offer : null;
}

/** Each network's own app: what keys it needs in .env, network by network. */
export const NETWORK_APPS_DOCS = "https://github.com/postory-io/postory/tree/main/docs/networks";

/**
 * On a server people run themselves: the networks it shows connect with this server's own app keys, the rest once
 * their keys are in its .env file (a newcomer met only the cloud's offer and never learned of that path).
 */
export function OwnNetworkAppsNote({ className }: { className?: string }) {
  const intl = useIntl();
  if (!OWN_NETWORK_APPS) return null;
  return (
    <p className={cn("text-sm text-dim", className)} data-testid="own-network-apps">
      {intl.formatMessage(
        {
          id: "accounts.own_apps.note",
          defaultMessage:
            "More networks connect with your own app: add its keys to this server's .env file and restart. <a>How, network by network</a>",
        },
        {
          a: (chunks) => (
            <a href={NETWORK_APPS_DOCS} target="_blank" rel="noreferrer" className="text-spot-text underline-offset-2 hover:underline">
              {chunks}
            </a>
          ),
        },
      )}
    </p>
  );
}

/** "Connect through Postory Cloud" and its trial, under a greyed network's name. */
export function CloudOfferLines({ offer, className }: { offer: CloudOffer; className?: string }) {
  const intl = useIntl();
  return (
    <span className={cn("block text-sm text-muted-foreground", className)}>
      <span className="block">
        {intl.formatMessage({ id: "accounts.cloud_offer.connect", defaultMessage: "Connect through Postory Cloud" })}
      </span>
      {offer.trial_days ? (
        <span className="block text-dim">
          {intl.formatMessage(
            { id: "accounts.cloud_offer.trial", defaultMessage: "{days, plural, one {# day} other {# days}} free" },
            { days: offer.trial_days },
          )}
        </span>
      ) : null}
    </span>
  );
}

/**
 * Settings → Channels of such a copy: each of those networks greyed, its click leading to Settings → Postory Cloud,
 * where the copy is linked (a linked copy connects them through the cloud from the picker itself).
 */
export function CloudOfferCards() {
  const offer = useCloudOffer();
  if (!offer) return <OwnNetworkAppsNote className="mt-4" />;
  return (
    <div className="@container mt-4" data-testid="cloud-offer">
      <ul className="grid gap-3 grid-cols-1 @xl:grid-cols-2 @4xl:grid-cols-3">
        {offer.networks.map((platform) => (
          <li key={platform} className="min-w-0">
            <Link
              href={CLOUD_SETTINGS}
              data-testid={`cloud-offer-${platform}`}
              className="flex h-full items-center gap-3.5 rounded-2xl border border-dashed border-line2 px-4 py-3.5 transition-colors hover:border-spot-text hover:bg-spot-text/[0.04] focus-visible:outline-2 focus-visible:outline-spot-text"
            >
              <PlatformBadge platform={platform} size={36} className="opacity-45 grayscale" />
              <span className="min-w-0">
                <span className="block font-display text-[15px] font-title tracking-[-0.01em] text-dim">
                  {platformName(platform)}
                </span>
                <CloudOfferLines offer={offer} />
              </span>
            </Link>
          </li>
        ))}
      </ul>
      <OwnNetworkAppsNote className="mt-3" />
    </div>
  );
}
