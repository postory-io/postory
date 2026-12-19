import type { ChannelPlanSummary } from "@/services/usage";

interface ChannelPlanPanelProps {
  summary: ChannelPlanSummary | null;
  onChange: (summary: ChannelPlanSummary) => void;
  onRestore: () => void;
}

export function ChannelPlanPanel(_props: ChannelPlanPanelProps) {
  return null;
}
