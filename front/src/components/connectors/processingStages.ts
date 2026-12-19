import type { IntlShape } from "react-intl";

/**
 * The connect-time analysis stages, shared by every surface that reports
 * progress (the accounts card, the X post-signup wizard).
 *
 * The ORDER here must match the backend's `processing_stage` writes, or the
 * progress bar goes backwards mid-run:
 *   - X: `services/x_connector.run_x_background_analysis` — replies are fetched
 *     right after posts.
 *   - Threads: `services/connectors.py` — replies come after style analysis,
 *     before the voice profile.
 *   - Everything else skips replies entirely.
 */

export type ProcessingStage =
  | "fetching_posts"
  | "fetching_replies"
  | "analyzing_style"
  | "building_voice";

export function stagesForPlatform(platform: string): ProcessingStage[] {
  if (platform === "x") {
    return [
      "fetching_posts",
      "fetching_replies",
      "analyzing_style",
      "building_voice",
    ];
  }
  if (platform === "threads") {
    return [
      "fetching_posts",
      "analyzing_style",
      "fetching_replies",
      "building_voice",
    ];
  }
  return ["fetching_posts", "analyzing_style", "building_voice"];
}

interface StageCounts {
  postsFetched?: number | null;
  repliesFetched?: number | null;
}

/** One-line "what's happening right now" label, with live counts when we have them. */
export function localizedStageLabel(
  intl: IntlShape,
  stage: string | null | undefined,
  counts: StageCounts = {},
): string {
  const posts = counts.postsFetched ?? 0;
  switch (stage) {
    case "fetching_posts":
      return intl.formatMessage({
        id: "connectors.stage.fetching_posts",
        defaultMessage: "Fetching your posts...",
      });
    case "fetching_replies":
      return intl.formatMessage(
        {
          id: "connectors.stage.fetching_replies",
          defaultMessage:
            "Fetching your replies...{count, plural, =0 {} other { ({count})}}",
        },
        { count: counts.repliesFetched ?? 0 },
      );
    case "analyzing_style":
      return intl.formatMessage(
        {
          id: "connectors.stage.analyzing_style",
          defaultMessage:
            "Analysing your posts...{count, plural, =0 {} one { (# post)} other { (# posts)}}",
        },
        { count: posts },
      );
    case "building_voice":
      return intl.formatMessage(
        {
          id: "connectors.stage.building_voice",
          defaultMessage:
            "Building the writing profile...{count, plural, =0 {} one { (# post)} other { (# posts)}}",
        },
        { count: posts },
      );
    default:
      return intl.formatMessage({
        id: "connectors.stage.default",
        defaultMessage: "Training AI on your profile...",
      });
  }
}
