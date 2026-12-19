import type { IntlShape } from "react-intl";

import { networkCapability, networkDescriptor, postTypes } from "@/lib/networkLimits";

export interface FirstAsk {
  id: "replies" | "week" | "picture" | "video";
  text: string;
}

const takesText = (platform: string) => postTypes(platform).some((type) => !type.media_required);
const takesPictures = (platform: string) =>
  postTypes(platform).some((type) => type.media_kinds.includes("image") && type.required_kind !== "video");

/**
 * What a user can ask their AI app first, for the networks they have connected:
 * an ask never names a job none of them can do (a YouTube-only user was offered
 * "posts for X, Threads, Bluesky or LinkedIn" and replies).
 * Read from the network catalog, so a new network needs nothing here. No
 * catalog or no channel yet: the two general jobs.
 */
export function firstAsks(intl: IntlShape, platforms: readonly string[]): FirstAsk[] {
  const known = [...new Set(platforms)].filter((platform) => postTypes(platform).length > 0);
  const names = (list: string[]) =>
    // `name` is the network in a sentence ("LinkedIn"), `label` the channel kind ("LinkedIn Personal").
    intl.formatList(list.map((platform) => networkDescriptor(platform)?.name ?? platform), { type: "conjunction" });
  const text = known.filter(takesText);
  const media = known.filter((platform) => !takesText(platform));
  const picture = media.filter(takesPictures);
  const video = media.filter((platform) => !takesPictures(platform));

  const replies: FirstAsk = {
    id: "replies",
    text: intl.formatMessage({
      id: "mcp.manage.try_ask_replies",
      defaultMessage: "Draft answers to my new replies and show them to me first.",
    }),
  };
  const answersReplies = known.some((platform) => networkCapability(platform, "replies") === "available");
  if (known.length === 0 || text.length > 0) {
    const week: FirstAsk = {
      id: "week",
      text: text.length
        ? intl.formatMessage(
            { id: "mcp.manage.try_ask_plan_week_networks", defaultMessage: "Draft next week's posts for {networks}, then schedule them." },
            { networks: names(text) },
          )
        : intl.formatMessage({ id: "mcp.manage.try_ask_plan_week", defaultMessage: "Draft next week's posts for my channels, then schedule them." }),
    };
    return [...(known.length === 0 || answersReplies ? [replies] : []), week, ...mediaAsks(intl, names, picture, video)].slice(0, 3);
  }
  // Only media networks: the post job first, it works on a brand-new account.
  return [...mediaAsks(intl, names, picture, video), ...(answersReplies ? [replies] : [])].slice(0, 3);
}

function mediaAsks(
  intl: IntlShape,
  names: (list: string[]) => string,
  picture: string[],
  video: string[],
): FirstAsk[] {
  const asks: FirstAsk[] = [];
  if (picture.length) {
    asks.push({
      id: "picture",
      text: intl.formatMessage(
        { id: "mcp.manage.try_ask_picture", defaultMessage: "Make an image for {networks}, write the caption and schedule it for tomorrow at 6 PM." },
        { networks: names(picture) },
      ),
    });
  }
  if (video.length) {
    asks.push({
      id: "video",
      text: intl.formatMessage(
        { id: "mcp.manage.try_ask_video", defaultMessage: "Schedule my video to {networks} for tomorrow at 6 PM." },
        { networks: names(video) },
      ),
    });
  }
  return asks;
}
