// front/src/app/[lang]/(protected)/calendar/page.tsx
"use client";

import { useIntl } from "react-intl";

import { useCreditPurchaseReturn } from "@/components/billing/useCreditPurchaseReturn";
import { ChannelPanelList, useChannelPanelText } from "@/components/connectors/ChannelPanelList";
import { SidePanel, SidePanelButton } from "@/components/layout/side-panel/SidePanel";
import { useSidePanelState } from "@/components/layout/side-panel/useSidePanelState";
import { AppTopBar } from "@/components/layout/topbar/AppTopBar";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { accountLabel } from "@/lib/platformNames";

import { CalendarBoard } from "./_lib/CalendarBoard";
import { CalendarModeToggle } from "./_lib/CalendarModeToggle";
import { PostsListMode } from "./_lib/list/PostsListMode";
import { useCalendarPageState } from "./_lib/useCalendarPageState";

/** "1" pinned, "0" collapsed by the user; absent: pinned (the list is the page's navigation). */
const CALENDAR_PANEL_KEY = "postory-calendar-panel-pinned";

/**
 * The Calendar page: the calendar (Today / Week / Month / Day) or the posts
 * list (Drafts · Scheduled · Published, and the Archive), switched in place by
 * the Calendar | List toggle at the end of each mode's row under the bar. The
 * bar is declared once for both modes: the page's title alone.
 * One page state — the view
 * from the URL, the remembered mode, the one account filter — feeds both
 * (the Drafts page merged in; `/drafts` 308s here).
 *
 * The account filter is the Channels side panel: All channels, then each account — pinned open from lg until
 * the user collapses it; on phones its Sheet, from the bar's Channels button.
 */
export default function CalendarPage() {
  const intl = useIntl();
  // A credit pack bought over the composer comes back here, to the draft it was writing.
  useCreditPurchaseReturn();
  const state = useCalendarPageState();
  const panel = useSidePanelState(CALENDAR_PANEL_KEY, { defaultPinned: true });
  const { title: channelsTitle, toggleLabels } = useChannelPanelText();
  const modeToggle = <CalendarModeToggle mode={state.mode} onModeChange={state.setMode} />;
  const select = (id: string | null) => {
    state.handleSelectConnector(id);
    // A peek or the Sheet gives way to the calendar it filtered; a pin stays.
    panel.closePeek();
    panel.setSheetOpen(false);
  };
  // The remembered filter says whose posts these are where the panel is not open beside the page.
  const shown = state.connectors.find((c) => c.id === state.filterConnectionId) ?? null;
  const showingOnly = (label: string) =>
    shown
      ? intl.formatMessage(
          { id: "side_panel.showing_only", defaultMessage: "{label}, showing only {account}" },
          { label, account: accountLabel(shown) },
        )
      : label;
  const shownMark = (size: number) =>
    shown ? (
      <PlatformAvatar
        platform={shown.platform}
        avatarUrl={shown.platform_avatar_url}
        username={shown.platform_username}
        displayName={shown.platform_display_name}
        size={size}
      />
    ) : undefined;
  return (
    <SidePanel
      state={panel}
      title={channelsTitle}
      toggleLabels={{ ...toggleLabels, expand: showingOnly(toggleLabels.expand) }}
      marker={shownMark(16)}
      testId="calendar-panel"
      renderBody={() => (
        <ChannelPanelList
          accounts={state.connectorsLoading ? null : state.connectors}
          selectedId={state.filterConnectionId}
          onSelect={select}
          filter
        />
      )}
    >
      <AppTopBar
        title={intl.formatMessage({ id: "nav.calendar", defaultMessage: "Calendar" })}
        start={
          <SidePanelButton
            label={channelsTitle}
            name={showingOnly(channelsTitle)}
            marker={shownMark(20)}
            onClick={() => panel.setSheetOpen(true)}
            iconBelowSm
          />
        }
      />
      {state.mode === "list"
        ? <PostsListMode state={state} modeToggle={modeToggle} />
        : <CalendarBoard state={state} modeToggle={modeToggle} />}
    </SidePanel>
  );
}
