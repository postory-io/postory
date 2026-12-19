"use client";

import { createContext, useContext, useMemo } from "react";
import type { IntlShape } from "react-intl";
import type { ConnectorResponse } from "@/types/connector";
import { cloudLines } from "@/lib/cloudLines";

/**
 * Which accounts cannot auto-publish right now, and why.
 *
 * The scheduler skips rows whose connection is plan-paused or suspended over the
 * plan's account cap. It leaves them `pending`, so the card kept reading
 * "Scheduled · <a date in the past>" with nothing anywhere saying the post was
 * being held — and on resume they all went out at once.
 *
 * A context rather than a prop: post cards are rendered five levels down from
 * the page that already loads the connector roster (Today, Week, Month, List,
 * History and the Upcoming strip all mount them), and no card needs anything
 * else about a connection.
 */
export type HeldReason = "paused" | "suspended";

const HeldConnectionsContext = createContext<Record<string, HeldReason>>({});

/**
 * Every account still on the roster. A draft keeps its per-account version key
 * after that account is disconnected, so without this a legacy draft claimed
 * targets that no longer exist and read "Multi-account · 2 accounts".
 */
const KnownConnectionsContext = createContext<Set<string> | null>(null);

interface Connectorish {
  id: string;
  is_plan_paused?: boolean;
  suspended?: boolean;
  /** Token health: a Publish now checks it first (`usePublishNowCheck`). */
  token_status?: ConnectorResponse["token_status"];
  requires_reauth?: boolean;
  platform?: string | null;
  platform_username?: string | null;
  platform_display_name?: string | null;
  platform_avatar_url?: string | null;
}

/** The roster itself, for what draws an account with no post on screen (Day's free posting slots). */
const RosterContext = createContext<readonly Connectorish[]>([]);

export function HeldConnectionsProvider({
  connectors,
  children,
}: {
  connectors: Connectorish[];
  children: React.ReactNode;
}) {
  const held = useMemo(() => {
    const map: Record<string, HeldReason> = {};
    for (const connector of connectors) {
      // Suspension is the harder stop of the two, so it wins the label.
      if (connector.suspended) map[connector.id] = "suspended";
      else if (connector.is_plan_paused) map[connector.id] = "paused";
    }
    return map;
  }, [connectors]);

  const known = useMemo(
    () => new Set(connectors.map((connector) => connector.id)),
    [connectors],
  );

  return (
    <HeldConnectionsContext.Provider value={held}>
      <KnownConnectionsContext.Provider value={known}>
        <RosterContext.Provider value={connectors}>{children}</RosterContext.Provider>
      </KnownConnectionsContext.Provider>
    </HeldConnectionsContext.Provider>
  );
}

/** The connected accounts (empty outside the calendar page, or before they load). */
export function useRoster(): readonly Connectorish[] {
  return useContext(RosterContext);
}

/** `null` when the account can publish normally (or is unknown here). */
export function useHeldReason(connectionId: string | null): HeldReason | null {
  const held = useContext(HeldConnectionsContext);
  if (!connectionId) return null;
  return held[connectionId] ?? null;
}

/**
 * Drop target accounts that are no longer connected.
 *
 * An empty roster means "not loaded yet" (the calendar page starts with `[]`
 * and fills after a fetch) or "no accounts at all" — filtering in either case
 * would hide a real target for a frame, so the ids pass through untouched.
 * Outside the provider (dashboard, post pickers) there is no roster to check.
 */
export function useLiveConnectionIds(ids: string[]): string[] {
  const known = useContext(KnownConnectionsContext);
  if (!known || known.size === 0) return ids;
  return ids.filter((id) => known.has(id));
}

/** Why a held post's delivery is not going out, in the app locale. */
export function heldLabel(reason: HeldReason, intl: IntlShape): string {
  const line = reason === "paused" ? cloudLines.heldPlanPaused : cloudLines.heldOverPlanLimit;
  return line?.(intl.formatMessage) ?? intl.formatMessage({ id: "schedule_row.hold.suspended", defaultMessage: "Held · channel paused" });
}
