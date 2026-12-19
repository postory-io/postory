import type { ChannelPlanSummary } from "@/services/usage";

interface AccountSlotPurchaseDialogProps {
  open: boolean;
  slots: ChannelPlanSummary | null;
  busy: boolean;
  mode?: "connect" | "reactivate";
  onClose: () => void;
  onConfirm: () => void;
  onBuyCredits: () => void;
}

export function AccountSlotPurchaseDialog(_props: AccountSlotPurchaseDialogProps) {
  return null;
}
