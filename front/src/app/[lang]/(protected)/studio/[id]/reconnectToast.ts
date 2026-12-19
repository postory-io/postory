import type { IntlShape } from "react-intl";
import { toast } from "sonner";

import { reconnectChannel, type ReconnectTarget } from "@/components/connectors/reconnect";

/**
 * The Studio's refusal of a publish or schedule on an account that needs
 * reconnecting: a sticky toast with "Reconnect now", which opens that account's
 * connect flow here (`reconnectChannel`; several accounts: Channels). One look for
 * the card's Post to and its Queue / Publish now. Shown at the top with a close
 * button: it stays until acted on or closed, and at the app's bottom-center it
 * covered the chat composer.
 */
export function showReconnectToast(
  message: string,
  formatMessage: IntlShape["formatMessage"],
  account: ReconnectTarget | null,
) {
  toast.error(message, {
    duration: Infinity,
    position: "top-center",
    closeButton: true,
    action: {
      label: formatMessage({ id: "studio.project.reconnect_now", defaultMessage: "Reconnect now" }),
      onClick: () => reconnectChannel(account, "studio_toast"),
    },
  });
}
