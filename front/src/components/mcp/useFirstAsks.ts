"use client";

import { useEffect, useState } from "react";
import { useIntl } from "react-intl";

import { ensureNetworksLoaded } from "@/contexts/NetworksContext";
import { listConnectors } from "@/services/connectors";

import { firstAsks, type FirstAsk } from "./firstAsks";

/**
 * The signed-in user's first asks, fitted to their connected channels. `null`
 * until the channels and the network catalog answer, so a general ask never
 * flashes before the fitted one; a failed read gives the general ones.
 */
export function useFirstAsks(enabled = true): FirstAsk[] | null {
  const intl = useIntl();
  const [platforms, setPlatforms] = useState<string[] | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let active = true;
    Promise.all([listConnectors(), ensureNetworksLoaded()])
      .then(([{ connectors }]) => {
        if (active) setPlatforms(connectors.map((connector) => connector.platform));
      })
      .catch((error: unknown) => {
        console.error("Could not load channels for the first asks", error);
        if (active) setPlatforms([]);
      });
    return () => { active = false; };
  }, [enabled]);

  return platforms === null ? null : firstAsks(intl, platforms);
}
