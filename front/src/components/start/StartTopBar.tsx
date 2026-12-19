"use client";

import { useIntl } from "react-intl";

import { AppTopBar } from "@/components/layout/topbar/AppTopBar";
import { StudioProjectsButton } from "@/components/studio/panel/ChatPanel";

/**
 * The start page's part of the shell's bar: its title, "AI Studio", as every
 * page has one, and on phones the Chats button beside the
 * shell's menu. The bar's right-hand items are the shell's, as on every page.
 */
export function StartTopBar() {
  const intl = useIntl();
  const title = intl.formatMessage({ id: "nav.home", defaultMessage: "AI Studio" });
  return <AppTopBar title={title} start={<StudioProjectsButton iconBelowSm />} />;
}
