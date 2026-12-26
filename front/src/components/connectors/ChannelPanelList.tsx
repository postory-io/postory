"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useState } from "react";
import { LayoutGrid, Loader2 } from "lucide-react";
import { useIntl } from "react-intl";

/** Lazy: the connect flow (every network's config and client) loads only when an empty list's link is pressed. */
const ConnectAccountsModal = dynamic(
  () => import("@/components/connectors/ConnectAccountsModal").then((m) => m.ConnectAccountsModal),
  { ssr: false },
);
import { SIDE_PANEL_LIST_CLASS, sidePanelRowClass } from "@/components/layout/side-panel/sidePanelRow";
import { AccountIdentity } from "@/components/ui/platform-avatar";
import { cn } from "@/lib/utils";
import type { ConnectorResponse } from "@/types/connector";
import { cloudLines } from "@/lib/cloudLines";

/** Where a list over the plan's cap sends the user to manage it. */
const CHANNELS_PATH = "/settings/channels";
const AVATAR_SIZE = 28;

/** An empty list's Connect a channel: the one channel picker, here, as every other entry opens it. */
function ConnectChannelLink() {
  const intl = useIntl();
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="tap-target mt-1 self-start px-2 text-sm font-medium text-spot-text underline-offset-2 hover:underline"
      >
        {intl.formatMessage({ id: "side_panel.connect_channel", defaultMessage: "Connect a channel" })}
      </button>
      {open && <ConnectAccountsModal open onOpenChange={setOpen} entryPoint="side_panel" />}
    </>
  );
}

interface ChannelPanelListProps {
  /** null while they load. */
  accounts: ConnectorResponse[] | null;
  /** The shown account; null is "All channels" where the list offers it. */
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  /**
   * The calendar's filter: "All channels" first, accounts over the plan's cap
   * left out with a note — as its account dropdown did. Analytics shows one
   * account at a time: neither.
   */
  filter?: boolean;
  /** The line for an empty list; Analytics lists only the channels it covers. */
  emptyLine?: string;
  /** Load failed: the page says so; the list shows nothing. */
  error?: boolean;
}

/** A round 28px glyph standing in for an avatar (All channels). */
function Glyph({ icon: Icon }: { icon: typeof LayoutGrid }) {
  return (
    <span className="flex size-7 shrink-0 items-center justify-center rounded-full bg-foreground/[0.06]">
      <Icon className="size-3.5" strokeWidth={1.75} aria-hidden />
    </span>
  );
}

/**
 * The connected accounts as a side panel's list (Calendar's and Analytics'
 * Channels column): each row the account's avatar
 * with its platform badge and its handle; a click shows that account, the
 * selected row inverted. No accounts: one line and a link to connect one.
 */
export function ChannelPanelList({ accounts, selectedId, onSelect, filter = false, emptyLine, error = false }: ChannelPanelListProps) {
  const intl = useIntl();
  if (error) return null;
  if (accounts === null) {
    return (
      <div className="flex justify-center py-8">
        <Loader2 className="size-4 animate-spin text-muted-foreground" aria-hidden />
      </div>
    );
  }
  // Accounts suspended by the plan cap can't be posted from: the filter leaves them out, as its dropdown did.
  const shown = filter ? accounts.filter((account) => !account.suspended) : accounts;
  const hiddenCount = accounts.length - shown.length;
  if (accounts.length === 0) {
    return (
      <div className={SIDE_PANEL_LIST_CLASS} data-testid="channel-panel-empty">
        <p className="px-2 text-sm text-muted-foreground">
          {emptyLine ?? intl.formatMessage({ id: "side_panel.no_channels", defaultMessage: "No channels connected yet." })}
        </p>
        <ConnectChannelLink />
      </div>
    );
  }
  const row = (id: string | null, content: React.ReactNode, key: string) => {
    const active = selectedId === id;
    return (
      <li key={key}>
        <button
          type="button"
          aria-current={active ? "true" : undefined}
          data-testid={`channel-panel-row-${key}`}
          className={cn(sidePanelRowClass(active), "py-1.5")}
          onClick={() => onSelect(id)}
        >
          {content}
        </button>
      </li>
    );
  };
  return (
    <nav
      aria-label={intl.formatMessage({ id: "side_panel.channels", defaultMessage: "Channels" })}
      className={SIDE_PANEL_LIST_CLASS}
      data-testid="channel-panel-list"
    >
      <ul className="space-y-0.5">
        {filter && row(null, <>
          <Glyph icon={LayoutGrid} />
          <span className="truncate">{intl.formatMessage({ id: "side_panel.all_channels", defaultMessage: "All channels" })}</span>
        </>, "all")}
        {shown.map((account) => row(account.id, (
          <AccountIdentity
            platform={account.platform}
            avatarUrl={account.platform_avatar_url}
            username={account.platform_username}
            displayName={account.platform_display_name ?? null}
            verifiedType={account.verified_type ?? null}
            size={AVATAR_SIZE}
            labelClassName="text-inherit"
            containerClassName="gap-2.5"
          />
        ), account.id))}
      </ul>
      {hiddenCount > 0 && cloudLines.channelsHidden && (
        <p className="mt-3 px-2 text-xs text-muted-foreground">
          {cloudLines.channelsHidden(intl.formatMessage, hiddenCount)}{" "}
          <Link href={CHANNELS_PATH} className="text-primary underline hover:text-primary/80">
            {intl.formatMessage({ id: "chat_accounts.manage", defaultMessage: "Manage in Channels" })}
          </Link>
        </p>
      )}
    </nav>
  );
}

/** The Channels panel's words, one set for Calendar and Analytics. */
export function useChannelPanelText() {
  const intl = useIntl();
  return {
    title: intl.formatMessage({ id: "side_panel.channels", defaultMessage: "Channels" }),
    toggleLabels: {
      expand: intl.formatMessage({ id: "side_panel.channels_expand", defaultMessage: "Expand channels" }),
      pin: intl.formatMessage({ id: "side_panel.channels_pin", defaultMessage: "Keep channels open" }),
      collapse: intl.formatMessage({ id: "side_panel.channels_collapse", defaultMessage: "Collapse channels" }),
    },
  };
}
