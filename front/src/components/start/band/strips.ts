import type { BandFacts, Strip } from "./board";

/**
 * The slim strip above the board (`pickBoard` puts it on top): an AI app's
 * publish waiting for the user's OK (`mcp-approval`).
 */
export function strips(facts: BandFacts): Strip[] {
  const out: Strip[] = [];
  const waiting = (facts.approvals ?? []).filter((a) => !a.expires_at || Date.parse(a.expires_at) > facts.now);
  if (facts.verified && waiting.length > 0) {
    out.push({
      id: "mcp-approval",
      icon: "approval",
      title: { id: "start.band.approval.title", defaultMessage: "Your AI agent is waiting for your OK to publish." },
      cta: {
        kind: "link",
        href:
          waiting.length === 1
            ? `/ai-apps/approve?proposal=${encodeURIComponent(waiting[0].proposal_id)}`
            : "/settings/ai-apps",
        label: { id: "start.band.approval.cta", defaultMessage: "Review" },
      },
    });
  }
  return out;
}
