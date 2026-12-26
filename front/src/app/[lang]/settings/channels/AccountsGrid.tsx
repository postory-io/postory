import { Loader2, Plus } from "lucide-react";
import { FormattedMessage, useIntl } from "react-intl";

import { ConnectorCard } from "@/components/connectors/ConnectorCard";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import type { ConnectorResponse } from "@/types/connector";
import { PlatformBadge } from "@/components/ui/platform-badge";
import {
  PLATFORM_CONNECT_CONFIG,
  connectTileName,
} from "@/components/connectors/platformConnectConfig";
import { useOfferedConnectKeys } from "@/components/connectors/useOfferedConnectKeys";
import {
  connectKeyFor,
  connectKeyPlatform,
  type ConnectKey,
  type PlatformId,
} from "@/lib/connectablePlatforms";

/** The grid's networks in order: a connected account's card sits in its network's place. */
const GRID_PLATFORMS: readonly PlatformId[] = [
  "threads", "x", "bluesky", "linkedin", "instagram", "facebook", "tiktok",
  "youtube",
  "pinterest",
  "snapchat",
  "google_business",
  "mastodon",
  "telegram",
  "discord",
];

/** Every connect key the grid's networks may offer (a card's name is its network's first key). */
const GRID_KEYS: readonly ConnectKey[] = [
  "threads",
  "x",
  "bluesky",
  "linkedin",
  "instagram",
  "instagram_standalone",
  "facebook",
  "tiktok",
  "youtube",
  "pinterest",
  "snapchat",
  "google_business",
  "mastodon",
  "telegram",
  "discord",
];

interface AccountsGridProps {
  connections: ConnectorResponse[];
  isLoading: boolean;
  disconnecting: string | null;
  retrying: string | null;
  justCompletedIds: Set<string>;
  /** `connectionId`: the account a Reconnect fixes. */
  onConnect: (platform: string, isReconnect?: boolean, connectionId?: string) => void;
  onDisconnect: (connectionId: string) => void;
  onRetryAnalysis: (connectionId: string) => void;
  /** Opens the Add channel picker (the page owns it: its header button opens it too). */
  onAdd: () => void;
}

/**
 * Settings → Channels: the connected accounts' cards and one Add channel card
 * whose button opens the picker of every network — no empty card per
 * unconnected network.
 */
export function AccountsGrid(props: AccountsGridProps) {
  const intl = useIntl();
  // A network in preview is in the catalog of admins and app reviewers only.
  const offered = useOfferedConnectKeys(GRID_KEYS);
  if (props.isLoading) {
    return (
      <div className="flex items-center justify-center py-12">
        <Loader2 className="size-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  const offeredPlatforms = GRID_PLATFORMS.filter((platformId) =>
    offered.some((key) => connectKeyPlatform(key) === platformId),
  );
  const cards = offeredPlatforms.flatMap((platformId) => {
    const firstKey = offered.find((key) => connectKeyPlatform(key) === platformId)!;
    // A connected card is the network's: Instagram's two ways share its name.
    const name =
      platformId === "instagram" ? PLATFORM_CONNECT_CONFIG.instagram.label : connectTileName(intl, firstKey);
    const info = {
      id: platformId,
      name,
      iconSlug: platformId,
      // Personal profiles only: Postory cannot connect a company page.
      ...(platformId === "linkedin" && {
        description: intl.formatMessage({
          id: "accounts.platform.linkedin_description",
          defaultMessage: "Personal profile only — company pages can't be connected.",
        }),
      }),
    };
    return props.connections
      .filter((connection) => connection.platform === platformId)
      .map((connection) => (
        <ConnectorCard
          key={connection.id}
          platform={info}
          connection={connection}
          onDisconnect={() => props.onDisconnect(connection.id)}
          isDisconnecting={props.disconnecting === connection.id}
          onRetryAnalysis={() => props.onRetryAnalysis(connection.id)}
          isRetrying={props.retrying === connection.id}
          onReconnect={() =>
            props.onConnect(connectKeyFor(connection.platform, connection.auth_variant) ?? connection.platform, true, connection.id)
          }
          justCompleted={props.justCompletedIds.has(connection.id)}
        />
      ));
  });

  const addButton = (size: "card" | "lg") => (
    <Button variant={size === "lg" ? "accent" : "outline"} size={size === "lg" ? "lg" : "default"} className="max-sm:h-11" onClick={props.onAdd} data-testid="add-account">
      <Plus className="size-4" />
      <FormattedMessage id="accounts.grid.add_button" defaultMessage="Add channel" />
    </Button>
  );

  // No channel yet: one panel, the networks it reaches and the one action.
  if (cards.length === 0) {
    return (
      <div
        className="flex flex-col items-center gap-5 rounded-2xl border border-dashed border-line2 px-6 py-12 text-center"
        data-testid="accounts-empty"
      >
        <div className="flex flex-wrap justify-center gap-2" aria-hidden>
          {offeredPlatforms.map((platformId) => (
            <PlatformBadge key={platformId} platform={platformId} size={32} />
          ))}
        </div>
        <div className="space-y-1.5">
          <h3 className="font-display text-xl font-title tracking-[-0.02em] text-ink">
            {intl.formatMessage({ id: "accounts.empty.title", defaultMessage: "Connect your first channel" })}
          </h3>
          <p className="text-base text-muted-foreground sm:text-sm">
            {intl.formatMessage({
              id: "accounts.empty.description",
              defaultMessage: "Postory posts and schedules on the channels you connect.",
            })}
          </p>
        </div>
        {addButton("lg")}
      </div>
    );
  }

  // Columns by the grid's own width (a container query, so the Settings
  // section nav beside it counts): 1, then 2, and at most 3 — on a laptop or
  // desktop the full-width Channels tab holds 3 cards that breathe, never a
  // narrow 4th.
  return (
    <div className="@container">
      <div className="grid items-start gap-4 grid-cols-1 @xl:grid-cols-2 @4xl:grid-cols-3">
        {cards}
        {/* We kept this card; its button opens the picker. */}
        <Card>
          <CardHeader>
            <CardTitle className="text-base">
              <FormattedMessage id="accounts.grid.add_title" defaultMessage="Add Social Media Channel" />
            </CardTitle>
            <CardDescription>
              {/* Not every network is analysed (Mastodon, Telegram, Pinterest…): publishing is the promise. */}
              <FormattedMessage
                id="accounts.grid.add_description_publish"
                defaultMessage="Connect another channel to publish and schedule posts from Postory."
              />
            </CardDescription>
          </CardHeader>
          <CardContent>
            {addButton("card")}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
