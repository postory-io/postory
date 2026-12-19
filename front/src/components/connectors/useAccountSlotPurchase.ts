import { useCallback } from "react";

import type { ChannelPlanSummary } from "@/services/usage";
import type { ConnectorResponse } from "@/types/connector";

interface Options {
  connections: readonly ConnectorResponse[];
  accountSlots: ChannelPlanSummary | null;
  setAccountSlots: (slots: ChannelPlanSummary) => void;
  setSocialLimit: (limit: number | null) => void;
  loadUsage: () => Promise<ChannelPlanSummary | null>;
  loadConnections: () => Promise<ConnectorResponse[] | null>;
  openConnectModal: (platformId: string) => void;
}

const nothing = (): void => {};

/** A channel takes no room that has to be paid for: asking for it opens its connect window. */
export function useAccountSlotPurchase({ openConnectModal }: Options) {
  const openSlotPurchase = useCallback(
    async (platform?: string | null) => {
      if (platform) openConnectModal(platform);
    },
    [openConnectModal],
  );
  return {
    slotDialogOpen: false,
    slotIntent: "add" as "add" | "restore",
    buyingSlot: false,
    openSlotPurchase,
    closeSlotDialog: nothing,
    handlePurchaseSlot: nothing,
    handleFundSlot: nothing,
  };
}
