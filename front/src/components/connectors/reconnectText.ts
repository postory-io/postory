import type { IntlShape } from "react-intl";

import type { ReconnectedChannel } from "@/components/connectors/PlatformConnectModal";
import { accountLabel, platformName } from "@/lib/platformNames";

/** A reconnect drawer's title: the channel it is for, never the plain "Connect X". */
export function reconnectTitle(intl: IntlShape, channel: ReconnectedChannel): string {
  return intl.formatMessage(
    { id: "connectors.drawer.reconnect.title", defaultMessage: "Reconnect {name}" },
    { name: accountLabel(channel) },
  );
}

/** Which one to choose at the network: with two channels there, the wrong one leaves this one broken. */
export function reconnectLine(intl: IntlShape, channel: ReconnectedChannel): string {
  return intl.formatMessage(
    {
      id: "connectors.drawer.reconnect.line",
      defaultMessage: "Make sure you choose {name} on {network}. Another one won't restore this channel.",
    },
    { name: accountLabel(channel), network: platformName(channel.platform) },
  );
}
