"use client";

import { useIntl } from "react-intl";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  ResponsiveModal,
  ResponsiveModalContent,
  ResponsiveModalDescription,
  ResponsiveModalHeader,
  ResponsiveModalTitle,
} from "@/components/ui/responsive-modal";
import { reconnectChannel } from "@/components/connectors/reconnect";

/**
 * XReauthProvider's reconnect modal. "Reconnect X" opens the one reconnect
 * every surface opens (`reconnectChannel`: X's flow over the page, or Channels
 * in another tab when its sign-in would leave a page holding an unsaved post).
 * Its own module so the provider, in every page's bundle, loads it on the
 * first 409 only.
 */
export function XReauthDialogs({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const intl = useIntl();
  return (
      <ResponsiveModal open={open} onOpenChange={onOpenChange}>
        <ResponsiveModalContent data-testid="x-reauth-modal">
          <ResponsiveModalHeader>
            <ResponsiveModalTitle>
              {intl.formatMessage({ id: "connectors.x_reauth.title", defaultMessage: "Reconnect your X channel" })}
            </ResponsiveModalTitle>
            <ResponsiveModalDescription className="text-sm text-muted-foreground">
              {intl.formatMessage({
                id: "connectors.x_reauth.description",
                defaultMessage:
                  "We upgraded X sign-in to a newer, more secure version. Reconnect your X channel to keep posting and scheduling. It only takes a few seconds — your posts and settings are kept.",
              })}
            </ResponsiveModalDescription>
          </ResponsiveModalHeader>
          <div className="flex flex-col-reverse gap-2 p-4 pt-0 sm:flex-row sm:justify-end">
            <Button variant="outline" onClick={() => onOpenChange(false)}>
              {intl.formatMessage({ id: "connectors.x_reauth.later", defaultMessage: "Later" })}
            </Button>
            <Button
              onClick={() => {
                onOpenChange(false);
                reconnectChannel({ platform: "x" }, "x_reauth", () => toast.success(
                  intl.formatMessage({ id: "connectors.x_reauth.reconnected", defaultMessage: "X reconnected — you can retry your action now." }),
                ));
              }}
            >
              {intl.formatMessage({ id: "connectors.x_reauth.reconnect", defaultMessage: "Reconnect X" })}
            </Button>
          </div>
        </ResponsiveModalContent>
      </ResponsiveModal>
  );
}
