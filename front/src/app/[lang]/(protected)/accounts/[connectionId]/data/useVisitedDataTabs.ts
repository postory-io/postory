import { useCallback, useState } from "react";

import { VALID_TABS } from "@/components/connectors/data/dataPageText";

/** Keep opened lists live, including a new tab reached through a same-page link. */
export function useVisitedDataTabs(requestedTab: string | null) {
  const initial = requestedTab && VALID_TABS.includes(requestedTab)
    ? requestedTab
    : "posts";
  const [tab, setTab] = useState(initial);
  const [visitedTabs, setVisitedTabs] = useState<Set<string>>(() => new Set([initial]));
  const [seenTab, setSeenTab] = useState(requestedTab);

  // The URL can change while this page stays mounted. Apply it during render
  // so a tile link does not paint the previous tab for one frame.
  if (requestedTab !== seenTab) {
    setSeenTab(requestedTab);
    if (requestedTab && VALID_TABS.includes(requestedTab)) {
      setTab(requestedTab);
      setVisitedTabs((previous) => new Set(previous).add(requestedTab));
    }
  }

  const visitTab = useCallback((next: string) => {
    setTab(next);
    setVisitedTabs((previous) =>
      previous.has(next) ? previous : new Set(previous).add(next),
    );
  }, []);

  return { tab, visitedTabs, visitTab };
}
