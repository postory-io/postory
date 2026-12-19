"use client";

import { useIntl } from "react-intl";

import { StatusFrame } from "@/components/auth/StatusFrame";

/** A connect callback at work; also its page's Suspense fallback, the only thing the server sends there. */
export function ConnectingFrame({ platform }: { platform: string }) {
  const intl = useIntl();
  return (
    <StatusFrame>
      <p role="status">
        {intl.formatMessage({ id: "connectors.meta.connecting", defaultMessage: "Connecting {platform}…" }, { platform })}
      </p>
    </StatusFrame>
  );
}
