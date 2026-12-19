import type { ReactNode } from "react";

import type { MediaAsset } from "@/services/mediaLibrary";

/** This edition has no site of examples to feature anything on. */
export function useShowcaseCurator(): { curatorToken: string | undefined } | undefined {
  return undefined;
}

export function useFeatureOnSite(_asset: MediaAsset | null): { item: ReactNode; dialog: ReactNode } {
  return { item: null, dialog: null };
}

export function FeatureOnSiteDialog(_props: {
  target: { kind: "asset"; asset: MediaAsset } | { kind: "post"; postId: string; content: string };
  curatorToken: string | undefined;
  onClose: () => void;
}) {
  return null;
}
