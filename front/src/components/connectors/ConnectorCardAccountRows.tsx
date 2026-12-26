"use client";

import type { ReactNode } from "react";
import { FormattedMessage, useIntl } from "react-intl";
import { Database } from "lucide-react";
import { RiUserSettingsLine } from "@/components/ui/reactIconsSubset";

import { ConnectorDataLine } from "@/components/connectors/data/ConnectorDataLine";
import { DATA_ACCENT_TEXT } from "@/components/connectors/data/accountDataTheme";
import { useNetworks } from "@/contexts/NetworksContext";
import { hasAccountData, readsComments } from "@/lib/accountDataPlatforms";
import type { ConnectorDataSummary } from "@/types/accountData";
import { cloudLines } from "@/lib/cloudLines";
import { ConnectorCardRow, ConnectorCardRowList } from "./ConnectorCardRows";

/**
 * WHICH rows a platform's card gets — the one list both the healthy card and
 * every non-processing problem state render.
 *
 * Split out of `ConnectorCard.tsx` so a card with a dead token, a slot
 * suspension or a failed analysis keeps the same body as a connected one: the
 * archive and the AI profile stay readable whatever the token is doing, and the
 * problem shows as one `notice` row on top instead of replacing the list.
 * `ConnectorCardRows.tsx` still owns what a row looks like.
 *
 * `setupPending` is the same list during the first analysis: present, so the
 * account never looks like it lost its data page, and inert, because neither
 * the AI profile nor the archive exists yet.
 */
export function ConnectorCardAccountRows({
  platformId,
  connectionId,
  summary,
  notice,
  setupPending = false,
  paused = false,
  onCloud = false,
}: {
  platformId: string;
  connectionId: string;
  summary: ConnectorDataSummary | null | undefined;
  /** A `ConnectorCardNotice`, drawn as the list's first row. */
  notice?: ReactNode;
  /** The account is still being set up: show the rows, disable them. */
  setupPending?: boolean;
  /** Paused past the plan's channels: its pages do not open until then. */
  paused?: boolean;
  /** Held on Postory Cloud: its data is read there, so this copy has none to show. */
  onCloud?: boolean;
}) {
  const intl = useIntl();
  // Every network with an archive (the catalog's `archive` capability) gets the Data rows.
  useNetworks();
  const hasData = !onCloud && hasAccountData(platformId);
  // One sentence for every row, because one thing is true of all of them: the
  // destination exists but has nothing in it until the first analysis lands.
  const pending = setupPending
    ? intl.formatMessage({
        id: "connectors.row.setup_pending",
        defaultMessage: "Available once setup finishes.",
      })
    : paused
    ? cloudLines.channelPaused?.(intl.formatMessage)
    : undefined;
  const aiProfileTitle = intl.formatMessage({
    id: "connectors.row.ai_profile",
    defaultMessage: "Channel settings",
  });
  const accountDataTitle = intl.formatMessage({
    id: "connectors.row.account_data",
    defaultMessage: "Channel data",
  });
  const dataHref = `/accounts/${connectionId}/data`;
  // Every row's hue is a token that already names that thing elsewhere, never a
  // colour picked here: `--brand` for the chat row, `accent` for the Data row
  // through `accountDataTheme`.

  return (
    <ConnectorCardRowList>
      {notice}
      {/* Every network gets its settings page; one Postory reads no posts from
          (LinkedIn) has a writing profile the user writes by hand. */}
      <ConnectorCardRow
        icon={RiUserSettingsLine}
        title={aiProfileTitle}
        iconClassName="text-spot-text"
        description={
          <span className="block text-xs text-muted-foreground">
            <FormattedMessage
              id="connectors.row.ai_profile_description"
              defaultMessage="Posting slots, writing profile, bio and writer instructions."
            />
          </span>
        }
        href={`/accounts/${connectionId}`}
        unavailableTooltip={pending}
      />
      {hasData && (
        <ConnectorCardRow
          icon={Database}
          title={accountDataTitle}
          testId="connector-data-link"
          iconClassName={DATA_ACCENT_TEXT}
          href={dataHref}
          description={
            // No summary at all is a connection made before the archive
            // existed. It still gets the row — this is the only route to the
            // Data page — but it must not claim "0 posts", which reads as data
            // loss rather than "not refreshed yet".
            summary ? (
              <ConnectorDataLine summary={summary} />
            ) : (
              <span className="block text-xs text-muted-foreground">
                {readsComments(platformId) ? (
                  <FormattedMessage
                    id="connectors.row.account_data_browse"
                    defaultMessage="Your posts, comments and refreshes."
                  />
                ) : (
                  <FormattedMessage
                    id="connectors.row.account_data_browse_posts"
                    defaultMessage="Your posts and refreshes."
                  />
                )}
              </span>
            )
          }
          unavailableTooltip={pending}
        />
      )}
    </ConnectorCardRowList>
  );
}
