"use client";

import { useEffect, useRef } from "react";
import { redirect, useSearchParams } from "next/navigation";
import { useIntl } from "react-intl";
import type { LoopMedia } from "@/components/landing/home/homeMedia";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { McpSettings } from "./McpSettings";
import { McpActivityPanel } from "./McpActivityPanel";
import { McpPendingApprovals } from "./McpPendingApprovals";
import { McpConnectPanel } from "./McpConnectPanel";

const TABS = ["apps", "connect", "activity"] as const;
type Tab = (typeof TABS)[number];

/**
 * Settings → AI agents: Your agents · Connect an agent · Activity. API keys and
 * Webhooks are their own Settings tabs. Connect holds the app picker with each
 * app's short steps and the link to its public guide (`app/features/mcp`), so
 * the header's "Connect an agent" opens it, and steps aside there: on its own
 * tab it would do nothing.
 *
 */
export function McpPage({ introLoop }: { introLoop?: LoopMedia }) {
  const params = useSearchParams();
  const intl = useIntl();
  const tab = params.get("tab");
  const active: Tab = TABS.includes(tab as Tab) ? (tab as Tab) : "apps";
  // The header button leaves the page as Connect opens: the Connect tab takes its focus.
  const connectTab = useRef<HTMLButtonElement>(null);
  const takeFocus = useRef(false);
  useEffect(() => {
    if (active !== "connect" || !takeFocus.current) return;
    takeFocus.current = false;
    connectTab.current?.focus();
  }, [active]);
  if (tab === "keys" || tab === "webhooks") {
    redirect(`/settings/${tab === "keys" ? "api-keys" : "webhooks"}?${params}`);
    return null;
  }
  const changeTab = (value: string) => {
    const next = new URLSearchParams(params.toString());
    next.set("tab", value);
    window.history.pushState(null, "", `/settings/ai-apps?${next}`);
  };
  const openConnect = () => {
    takeFocus.current = true;
    changeTab("connect");
  };
  const trigger = "min-w-0 whitespace-normal px-2 text-center text-xs leading-tight sm:whitespace-nowrap sm:px-3 sm:text-sm pointer-coarse:min-h-10";

  return (
    <SettingsSection
      title={intl.formatMessage({ id: "mcp.manage.title", defaultMessage: "AI agents" })}
      actions={active !== "connect" && <Button size="sm" variant="accent" onClick={openConnect} data-testid="mcp-header-connect">{intl.formatMessage({ id: "mcp.manage.connect", defaultMessage: "Connect an agent" })}</Button>}
      description={
        <>
          <p className="max-w-xl">{intl.formatMessage({ id: "mcp.manage.intro", defaultMessage: "Connect AI agents to Postory, control their access, and see what they do." })}</p>
          <p className="mt-1 max-w-xl text-xs">{intl.formatMessage({ id: "mcp.manage.protocol", defaultMessage: "Works over MCP — the standard Claude, ChatGPT and other AI agents use." })}</p>
        </>
      }
      contentClassName="space-y-4"
    >
      {/* Above the tabs, not inside one: an approval expires in ten minutes,
          and it must not be hidden behind whichever tab the user last used. */}
      <McpPendingApprovals />
      <Tabs value={active} onValueChange={changeTab}>
        {/* From sm up each tab is as wide as its label and the row wraps: six
            equal grid columns let a long label ("…") run into its
            neighbour. */}
        <TabsList className="mb-4 grid h-auto w-full grid-cols-3 group-data-[orientation=horizontal]/tabs:h-auto sm:flex sm:w-fit sm:max-w-full sm:flex-wrap">
          <TabsTrigger value="apps" className={trigger}>{intl.formatMessage({ id: "mcp.manage.apps", defaultMessage: "Your agents" })}</TabsTrigger>
          <TabsTrigger ref={connectTab} value="connect" className={trigger}>{intl.formatMessage({ id: "mcp.manage.connect_tab", defaultMessage: "Connect an agent" })}</TabsTrigger>
          <TabsTrigger value="activity" className={trigger}>{intl.formatMessage({ id: "mcp.manage.activity", defaultMessage: "Activity" })}</TabsTrigger>
        </TabsList>
        <TabsContent value="apps"><McpSettings introLoop={introLoop} /></TabsContent>
        <TabsContent value="connect"><McpConnectPanel client={params.get("client")} /></TabsContent>
        <TabsContent value="activity"><McpActivityPanel /></TabsContent>
      </Tabs>
    </SettingsSection>
  );
}
