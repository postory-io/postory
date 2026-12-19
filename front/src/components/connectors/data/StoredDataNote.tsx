"use client";

import { useIntl } from "react-intl";

import { readsComments } from "@/lib/accountDataPlatforms";
import { profileCounts, type ProfileCountKey } from "@/components/connectors/connectorInsightsFormat";
import type { ConnectorDetailResponse } from "@/types/connector";

/**
 * «…» — everything a refresh reads is shown to the user (a
 * condition of the platforms' API access; plan, Data page). The profile counts
 * are the detail's own (`profileCounts`): Instagram's following and posts too,
 * a Page's followers only.
 */
export function StoredDataNote({ account }: { account: Pick<ConnectorDetailResponse, "platform" | "profile_insights"> }) {
  const intl = useIntl();
  const countLabel: Record<ProfileCountKey, string> = {
    followers: intl.formatMessage({ id: "connectors.stored.followers", defaultMessage: "Follower count" }),
    following: intl.formatMessage({ id: "connectors.stored.following", defaultMessage: "Following count" }),
    posts: intl.formatMessage({ id: "connectors.stored.post_count", defaultMessage: "Post count" }),
  };
  const counts = profileCounts(account.platform, account.profile_insights);
  const items = [
    intl.formatMessage({ id: "connectors.stored.posts", defaultMessage: "Posts from the last 90 days, with their numbers" }),
    // Comments only where the network gives them (the `replies` capability).
    ...(readsComments(account.platform)
      ? [intl.formatMessage({ id: "connectors.stored.comments", defaultMessage: "Comments under posts from the last 7 days" })]
      : []),
    ...(counts.length > 0 ? counts.map(({ key }) => countLabel[key]) : [countLabel.followers]),
    intl.formatMessage({ id: "connectors.stored.style", defaultMessage: "Writing profile" }),
  ];
  return (
    <section data-testid="stored-data-note" className="space-y-1.5">
      <h3 className="text-xs font-medium text-muted-foreground">
        {intl.formatMessage({ id: "connectors.stored.title", defaultMessage: "What we store" })}
      </h3>
      <ul className="flex flex-wrap gap-1.5">
        {items.map((item) => (
          <li key={item} className="rounded-md bg-muted px-2 py-1 text-xs text-foreground-secondary">
            {item}
          </li>
        ))}
      </ul>
    </section>
  );
}
