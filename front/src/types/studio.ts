/** A chat-list row: an agent chat (the Formatter's rows went with it). */
export type StudioProjectKind = "ai";
/**
 * What a post project was started from. Mirrors the backend `StudioSource`.
 * "agent" = the start page's one composer (conversation gets read tools; writing
 * and scheduling run their pipelines); "assist" = the old Post assistant card;
 * the rest are the old cards' pure generation. Sessions created before the cards
 * have none.
 */
export type StudioSource = "idea" | "link" | "draft" | "assist" | "agent";
/**
 * Which chat product a session belongs to. "posts" is the AI Post Studio (/studio);
 * "assistant" is a legacy Account Assistant chat (that product left Postory:
 * no page here opens one, and the backend takes no new turn in it). Mirrors the
 * backend `StudioSurface` literal; sessions with no value are treated as "posts".
 */
export type StudioSurface = "posts" | "assistant";

/** One account a chat writes for, as its row in the chat list shows it. */
export interface StudioProjectAccount {
  id: string;
  platform: string | null;
  username: string | null;
  displayName: string | null;
  avatarUrl: string | null;
}

export interface StudioProjectSummary {
  id: string;
  kind: StudioProjectKind;
  title: string;
  preview: string | null;
  /** The chat's accounts, the main one first. */
  accounts: StudioProjectAccount[];
  activityState: "idle" | "processing";
  /** It has a live public link: anyone with it reads the chat. */
  isPublic?: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface StudioProjectPage {
  projects: StudioProjectSummary[];
  nextCursor: string | null;
  hasMore: boolean;
}
