"use client";

import Link from "next/link";
import { usePathname } from "@/lib/i18n/usePathname";
import { useIntl } from "react-intl";

import { PageBody } from "@/components/layout/PageBody";
import { PageHeader } from "@/components/layout/PageHeader";
import { SidePanel, SidePanelButton } from "@/components/layout/side-panel/SidePanel";
import { SIDE_PANEL_LIST_CLASS, sidePanelRowClass } from "@/components/layout/side-panel/sidePanelRow";
import { useSidePanelState } from "@/components/layout/side-panel/useSidePanelState";
import { cn } from "@/lib/utils";

import { SETTINGS_TABS, isSettingsTabOpen as isOpen, settingsLayout } from "./settingsTabs";

/** "1" pinned, "0" collapsed by the user; absent: pinned (the sections are the page's navigation). */
const SETTINGS_PANEL_KEY = "postory-settings-panel-pinned";

/** The sections as the panel's list: icon and name, the open one inverted; a rule between the groups. */
function SettingsNav({ pathname, onNavigate }: { pathname: string | null; onNavigate: () => void }) {
  const intl = useIntl();
  return (
    <nav
      aria-label={intl.formatMessage({ id: "settings.navigation", defaultMessage: "Settings sections" })}
      className={SIDE_PANEL_LIST_CLASS}
      data-testid="settings-panel-list"
    >
      {SETTINGS_TABS.map((group, index) => (
        <ul key={group[0].href} className={cn("space-y-0.5", index > 0 && "mt-2 border-t border-line2 pt-2")}>
          {group.map(({ href, label, icon: Icon }) => {
            const active = isOpen(pathname, href);
            return (
              <li key={href}>
                <Link
                  href={href}
                  aria-current={active ? "page" : undefined}
                  className={cn(sidePanelRowClass(active), "h-9 pointer-coarse:h-11")}
                  onClick={onNavigate}
                >
                  <Icon className={cn("size-4 shrink-0", !active && "text-dim")} strokeWidth={1.75} aria-hidden />
                  <span className="truncate">{intl.formatMessage(label)}</span>
                </Link>
              </li>
            );
          })}
        </ul>
      ))}
    </nav>
  );
}

/**
 * The Settings workspace inside the guarded app shell. Its sections are the
 * app's one side panel ("every page follows one template
 * and behaves the same", as Calendar's Channels): pinned open from lg until
 * the user collapses it, a hover peek while collapsed, on phones its Sheet
 * from the bar's Sections button.
 */
export function SettingsWorkspace({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const intl = useIntl();
  const panel = useSidePanelState(SETTINGS_PANEL_KEY, { defaultPinned: true });
  const title = intl.formatMessage({ id: "settings.title", defaultMessage: "Settings" });
  const toggleLabels = {
    expand: intl.formatMessage({ id: "side_panel.settings_expand", defaultMessage: "Expand settings" }),
    pin: intl.formatMessage({ id: "side_panel.settings_pin", defaultMessage: "Keep settings open" }),
    collapse: intl.formatMessage({ id: "side_panel.settings_collapse", defaultMessage: "Collapse settings" }),
  };
  const navigate = () => {
    // A peek or the Sheet gives way to the section it opened; a pin stays.
    panel.closePeek();
    panel.setSheetOpen(false);
  };
  const layout = settingsLayout(pathname);
  return (
    <SidePanel
      state={panel}
      title={title}
      toggleLabels={toggleLabels}
      testId="settings-panel"
      renderBody={() => <SettingsNav pathname={pathname} onNavigate={navigate} />}
    >
      {/* While the toggle floats over the page's corner, the page starts clear of it (`--side-panel-inset`). */}
      <PageBody
        width={layout === "full" ? "full" : "wide"}
        align="start"
        className={cn("min-w-0 md:pl-[var(--side-panel-inset,1rem)]", layout === "contained" && "max-w-4xl")}
        data-settings-layout={layout}
      >
        {/* From md the section's heading (SettingsSection's h2, 28px) sits on the panel head's line, collapsed
            or pinned: its centre on the toggle's (11px + 32px / 2 = 27px down), so nothing jumps on pin. */}
        <PageHeader
          className="md:pt-[13px]"
          title={title}
          start={
            <SidePanelButton
              label={intl.formatMessage({ id: "side_panel.settings_sections", defaultMessage: "Sections" })}
              onClick={() => panel.setSheetOpen(true)}
              iconBelowSm
            />
          }
        />
        {children}
      </PageBody>
    </SidePanel>
  );
}
