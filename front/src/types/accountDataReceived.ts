import type { McpClientKind } from "@/types/mcpClient";
/**
 * One received reply — a reply someone else left on the user's post, as
 * `GET /api/accounts/{id}/data/content?stream=received_replies` sends it
 * (`services/x_data/received_read.serialize_received`).
 *
 * Hand-written: the route's `items` are `list[dict]` in OpenAPI, so the
 * generated types carry no shape for it. A leaf module — `accountData.ts`
 * imports it, never the other way round.
 */

/** The account that wrote a received reply. */
export interface AccountDataReceivedAuthor {
  id: string | null;
  username: string | null;
  display_name: string | null;
  avatar_url: string | null;
  followers: number | null;
  verified: boolean;
}

export interface AccountDataReceivedReply {
  id: string;
  text: string | null;
  permalink: string;
  posted_at: string | null;
  /** Same value as `posted_at` — the key the keyset cursor reads. */
  timestamp: string | null;
  lang: string | null;
  author: AccountDataReceivedAuthor;
  metrics: {
    likes: number | null;
    reposts: number | null;
    replies: number | null;
    quotes: number | null;
    views: number | null;
  };
  media_type: string | null;
  media_urls: string[];
  /** The user's post — or the user's own reply, for a follow-up — it answers. */
  in_reply_to: {
    id: string | null;
    kind: "post" | "reply" | null;
    text: string | null;
    posted_at: string | null;
    permalink: string | null;
  };
  conversation_id: string | null;
  /** The user has an archived reply to this one. */
  answered: boolean;
  my_answer: {
    id: string;
    text: string | null;
    posted_at: string | null;
    permalink: string | null;
    /**
     * The ANSWER's provenance, not the incoming reply's — the reply is someone
     * else's and Postory never wrote it. Present only for an answer sent
     * through a connected AI app (`back/app/services/x_data/provenance.py`).
     */
    created_via?: string | null;
    mcp_client_kind?: McpClientKind | null;
    mcp_client_label?: string | null;
    /**
     * The answer's own public counts, from its archived row. Absent when the
     * answer is known only from the thread walk (never archived).
     */
    metrics?: AccountDataReceivedReply["metrics"] | null;
  } | null;
  /**
   * The answer still waiting to go out — a draft or a queued reply
   * (`back/app/services/x_data/pending_answers.py`). Replies are kept off the
   * Drafts tabs and calendar, so this is where the web shows one. `null` when
   * there is none; absent from an older server.
   */
  pending_answer?: {
    post_id: string;
    text: string;
    status: "draft" | "scheduled";
    /** Earliest delivery that will still send on its own. */
    scheduled_at: string | null;
    /** Scheduled, with nothing left to send and a failed delivery. */
    failed: boolean;
    created_via: string | null;
    mcp_client_kind: McpClientKind | null;
    mcp_client_label: string | null;
  } | null;
  /** Filed by X under its low-quality sections. */
  low_quality: boolean;
  /** Gone from X since it was saved. */
  unavailable: boolean;
}
