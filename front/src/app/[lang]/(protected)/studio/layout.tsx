"use client";

import { useIntl } from "react-intl";

import { AppTopBar } from "@/components/layout/topbar/AppTopBar";
import { StudioProjectsButton } from "@/components/studio/panel/ChatPanel";
import { useStudioRail } from "@/components/studio/StudioRailContext";

/**
 * A session takes the shell's one bar, titled "Chat";
 * the chat's own header row under it is
 * unchanged. On phones the bar carries the Chats button (its icon alone below
 * sm, where the title gives it the room) — none while the panel is hidden (a
 * non-owner viewing a session). The chat panel itself is mounted by
 * `ProtectedLayoutClient`, so it outlives the move from `/app` to a session.
 */
export default function StudioLayout({ children }: { children: React.ReactNode }) {
  const intl = useIntl();
  const { railHidden } = useStudioRail();
  const title = intl.formatMessage({ id: "studio.page.chat_title", defaultMessage: "Chat" });
  return (
    <>
      <AppTopBar title={title} start={railHidden ? undefined : <StudioProjectsButton iconBelowSm />} />
      {children}
    </>
  );
}
