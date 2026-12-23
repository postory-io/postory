"use client";

import { useIntl } from "react-intl";

import { AppTopBar } from "@/components/layout/topbar/AppTopBar";
import { AccountIdentity } from "@/components/ui/platform-avatar";

/** Who the page is about — the bar's title, once the detail has loaded. */
export interface AccountTopBarIdentity {
  platform: string;
  platform_username?: string | null;
  platform_display_name?: string | null;
  platform_avatar_url?: string | null;
  verified_type?: string | null;
}

/**
 * The top bar of one account's pages (`/accounts/[id]`, `/accounts/[id]/data`):
 * ← Channels · the account (badged avatar, @handle, verified tick) as the
 * page's one `<h1>`. Both pages render it the same way, so the bar reads the
 * same on both tabs, and neither page draws an identity header or a heading of
 * its own. The bar carries no page actions.
 */
export function AccountTopBar({ account }: { account?: AccountTopBarIdentity | null }) {
  const intl = useIntl();
  return (
    <AppTopBar
      back={{
        href: "/settings/channels",
        label: intl.formatMessage({ id: "connectors.account.back_to_accounts", defaultMessage: "Channels" }),
        iconBelowSm: true,
      }}
      title={
        account && (
          <AccountIdentity
            platform={account.platform}
            avatarUrl={account.platform_avatar_url}
            username={account.platform_username}
            displayName={account.platform_display_name}
            verifiedType={account.verified_type}
            size={24}
            // The h1 clips (it truncates), and the platform badge hangs 2px
            // below the avatar: the padding keeps the badge inside it.
            containerClassName="py-0.5"
            // On a phone the handle takes the tick's room.
            labelClassName="text-base font-semibold max-sm:[&>svg]:hidden"
          />
        )
      }
    />
  );
}
