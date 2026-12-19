import type { MessageDescriptor } from "react-intl";

import type { GalleryPlatform } from "./galleryData";

/** What an agent task card draws under its prompt. */
export type AgentTaskResult = "plan" | "move" | "versions";

export interface AgentTask {
  id: string;
  result: AgentTaskResult;
  /** What was typed; "Use this prompt" hands it to the composer. */
  prompt: MessageDescriptor;
  /** The part of the prompt the user makes their own, selected as it lands: its link, or these words. */
  select?: "link" | MessageDescriptor;
  /** The network the task touched, shown on the card. */
  platform: GalleryPlatform;
  /** A task over several networks: each one's mark on the card (in place of `platform`'s). */
  platforms?: readonly GalleryPlatform[];
}

/**
 * The "Agent" tab: what the agent does for you beyond one post — only what it
 * really does today (plan into free slots, move a post, write one post for
 * each network).
 */
export const AGENT_TASKS: readonly AgentTask[] = [
  {
    id: "a1",
    result: "plan",
    platform: "x",
    prompt: { id: "start.gallery.a1.prompt", defaultMessage: "Plan 5 posts for next week at my best times" },
  },
  {
    id: "a2",
    result: "move",
    platform: "threads",
    prompt: { id: "start.gallery.a2.prompt", defaultMessage: "Move Thursday’s post to Friday at 6 PM" },
  },
  {
    id: "a6",
    result: "versions",
    platform: "x",
    platforms: ["x", "threads", "bluesky"],
    prompt: {
      id: "start.gallery.a6.prompt",
      defaultMessage: "Write a post for X, Threads and Bluesky: our café now opens at 7 AM on weekdays.",
    },
  },
];
