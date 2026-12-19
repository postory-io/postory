"use client";

import { createContext, useContext, type ReactNode } from "react";

import { AppTile } from "@/components/landing/home/HomeMarks";
import type { BandLoop } from "@/components/start/band/bandMedia";
import { offeredNetworks } from "@/components/start/band/offeredNetworks";
import type { SetupStepId } from "@/components/start/band/setupSteps";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { useNetworks } from "@/contexts/NetworksContext";

/**
 * The start band's posters (the landing's loops' first frames, each URL with
 * its `?v=` content version), handed down by the signed-in layouts — server
 * components, the only place `homeMedia` can read — so the header's Setup
 * popover shows its next step with the same picture as the band's card.
 */
export type SetupPosters = Partial<Record<BandLoop, string>>;

const PostersContext = createContext<SetupPosters>({});

export function SetupPostersProvider({ posters, children }: { posters: SetupPosters; children: ReactNode }) {
  return <PostersContext.Provider value={posters}>{children}</PostersContext.Provider>;
}

/** The poster of a setup step's loop (`SetupStep.loop`, the band's for the same step), when there is one. */
export function useStepPoster(loop: BandLoop): string | undefined {
  return useContext(PostersContext)[loop];
}

/** A step's marks, as the band's card draws them: the networks for connect, the AI apps for the AI step. */
export function StepMarks({ stepKey }: { stepKey: SetupStepId }) {
  const catalog = useNetworks();
  if (stepKey === "connect") {
    return (
      <span className="sp-marks" aria-hidden>
        {offeredNetworks(catalog).map((n) => (
          <PlatformBadge key={n.key} platform={n.key} size={20} iconSize={12} />
        ))}
      </span>
    );
  }
  if (stepKey === "ai") {
    return (
      <span className="sp-marks" aria-hidden data-testid="step-marks-ai">
        <AppTile app="chatgpt" scope="sp-chatgpt" />
        <AppTile app="claude" scope="sp-claude" />
      </span>
    );
  }
  return null;
}
