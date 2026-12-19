"use client";

import { useIntl, type MessageDescriptor } from "react-intl";
import { MdVerified } from "@/components/ui/reactIconsSubset";

interface VerifiedBadgeProps {
  type: string | null | undefined;
  /** A network that draws its check in its own colour: TikTok cyan, Instagram blue. */
  tone?: "tiktok" | "instagram";
  className?: string;
}

const toneMap: Record<NonNullable<VerifiedBadgeProps["tone"]>, string> = {
  tiktok: "text-[#20d5ec]",
  instagram: "text-[#0095f6]",
}

const colorMap: Record<string, string> = {
  blue: "text-[#1d9bf0]",
  business: "text-[#e2b719]",
  government: "text-[#829aab]",
}

// Tiers are distinguished by colour alone, so the aria-label is the only
// thing carrying the difference non-visually.
const labelMap: Record<string, MessageDescriptor> = {
  blue: { id: "verified_badge.blue", defaultMessage: "Verified" },
  business: { id: "verified_badge.business", defaultMessage: "Verified business" },
  government: { id: "verified_badge.government", defaultMessage: "Verified government" },
}

export function VerifiedBadge({ type, tone, className }: VerifiedBadgeProps) {
  const intl = useIntl();
  if (!type || !colorMap[type]) return null;

  return (
    <MdVerified
      aria-label={intl.formatMessage(labelMap[type])}
      className={`size-4 shrink-0 ${tone ? toneMap[tone] : colorMap[type]} ${className ?? ""}`}
    />
  );
}
