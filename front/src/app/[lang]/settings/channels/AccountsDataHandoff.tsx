"use client";

import { useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useIntl } from "react-intl";
import { toast } from "sonner";
import { ensureNetworksLoaded } from "@/contexts/NetworksContext";
import { hasAccountData } from "@/lib/accountDataPlatforms";
import { listConnectors } from "@/services/connectors";

/**
 * `?data=<id>` (and the old `&tab=import|autoupdate|activity`) is a public deep
 * link — the buy-credits return path, the /features/mcp CTAs, chat tips. The
 * Data drawer it used to open went with the import product,
 * so the link now lands on the account's Data page; `?tab=activity` keeps its
 * tab. `data=first` means "this user's X account", or their first Threads or
 * Bluesky one when they have no X.
 */
export function AccountsDataHandoff() {
  const intl = useIntl();
  const router = useRouter();
  const search = useSearchParams();
  const accountId = search.get("data");
  const tab = search.get("tab");

  useEffect(() => {
    if (!accountId) return;
    let cancelled = false;
    // A fresh owner-scoped list: a just-connected account may not yet be in the
    // already-mounted page's snapshot.
    // The catalog too: which networks have data is its `archive` capability.
    void Promise.all([listConnectors({ includePaused: true }), ensureNetworksLoaded().catch(() => undefined)])
      .then(([{ connectors }]) => {
        if (cancelled) return;
        const url = new URL(window.location.href);
        if (url.searchParams.get("data") !== accountId) return;
        const owned = connectors.filter((account) => hasAccountData(account.platform));
        const selected =
          accountId === "first"
            ? (owned.find((account) => account.platform === "x") ?? owned[0] ?? null)
            : (owned.find((account) => account.id === accountId) ?? null);
        // Consume our parameters once: list polling or a StrictMode replay must
        // never run the handoff twice.
        url.searchParams.delete("data");
        url.searchParams.delete("tab");
        window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
        if (selected) {
          const suffix = tab === "activity" ? "?tab=activity" : "";
          router.push(`/accounts/${encodeURIComponent(selected.id)}/data${suffix}`);
          return;
        }
        // Silence was the old answer to both, and it read as a broken link.
        toast.error(
          owned.length === 0
            ? intl.formatMessage({
                id: "accounts.handoff.connect_x_first",
                defaultMessage: "Connect an X, Threads, Bluesky, Instagram, Facebook, TikTok or Pinterest channel first",
              })
            : intl.formatMessage({
                id: "accounts.handoff.no_longer_connected",
                defaultMessage: "That channel is no longer connected",
              }),
        );
      })
      .catch((error) => {
        if (!cancelled) console.error("Failed to load the account data destination", error);
      });
    return () => {
      cancelled = true;
    };
  }, [accountId, intl, router, tab]);

  return null;
}
