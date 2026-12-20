import { apiRequest } from "@/services/api";
import { notifyCreditsSpent } from "@/services/usage";

/** One turn of the ephemeral in-modal assistant conversation. */
export interface AssistantMessage {
  role: "user" | "assistant";
  content: string;
}

/** An explicit execution source; an omitted source is API. */
/** Where an assistant edit runs: the API, or a local subscription provider (`claude_subscription`). */
export type AiSource = "api" | `${string}_subscription`;

/** Mirrors backend `AssistantEditRequest` (back/app/schemas/assistant.py). */
export interface AssistantEditRequest {
  ai_source?: AiSource;
  post_text: string;
  instruction: string;
  selected_text?: string | null;
  history?: AssistantMessage[];
  /** Product surface for bounded edit QA; older callers default to other. */
  caller?: "studio_modal" | "drafts_card" | "drafts_modal" | "calendar" | "home" | "other";
  /** Studio session ID; the server verifies ownership. */
  ref_id?: string | null;
  /** Active account in the composer. Its bio is injected as author-voice context. */
  social_connection_id?: string | null;
  /**
   * "Cut to N" only: one model call writes three versions and the backend
   * returns the longest within this cap, else the shortest (one billed call).
   */
  target_char_limit?: number | null;
  /**
   * The language the chat reply is written in (an English name, e.g.
   * "Ukrainian"); the post keeps its own. Absent = the model picks, as before.
   */
  reply_language?: string | null;
  /**
   * True when the instruction is the user's own typed text (the send box, its Try
   * again): it is answered in its own language. A one-tap command sends an English
   * instruction and leaves this false, so its reply takes `reply_language`.
   */
  instruction_typed?: boolean;
  /**
   * Thread mode: the active copy's parts in order. With `parts` or an `action`
   * the answer is `new_parts`, and `target_char_limit` caps each part.
   */
  parts?: string[] | null;
  /** The one part (1-based) to work on: the others are context and come back as they are. Absent: every part. */
  edit_part?: number | null;
  /** A one-tap copilot action; `adapt` needs `social_connection_id`. */
  action?: AssistantAction | null;
  /** The channels the post goes to (the composer's ticked ones) and each one's limit. */
  channels?: AssistantChannel[];
  /**
   * Format / Fix grammar / Fix & format: the server states the action and adds the
   * user's format rules (never with `action`).
   */
  quick_action?: QuickAction | null;
  /** The user's format rules without a quick action: Cut's "then format it". */
  format_rules?: boolean;
}

/** Mirrors backend `QuickAction` (back/app/schemas/assistant.py). */
export type QuickAction = "format" | "grammar" | "fix-format";

/** Mirrors backend `AssistantChannel`: a network's label and the characters it is written for. */
export interface AssistantChannel {
  label: string;
  char_limit?: number | null;
}

/** Mirrors backend `AssistantAction` (back/app/schemas/assistant.py). */
export type AssistantAction = "improve" | "shorten" | "thread" | "adapt";

/** Mirrors backend `AssistantEditResponse`. */
export interface AssistantEditResponse {
  reply: string;
  /** Full updated post text, or null when nothing changed. */
  new_post_text: string | null;
  /** A parts request's full updated copy, part by part; null when nothing changed. */
  new_parts?: string[] | null;
  /** For each of `new_parts`, the 1-based part sent that it comes from; null for a new one. */
  part_sources?: (number | null)[];
  /** The per-part cap the parts were measured against, null when none was known. */
  part_limit?: number | null;
  /** The 1-based parts still over `part_limit`. */
  parts_over_limit?: number[];
  /** The ask needs the Agent's chat (an image, another post, scheduling): `reply` says so in a line. */
  needs_chat?: boolean;
}

/**
 * Run one post-assistant edit. Verified Studio modal calls keep
 * bounded edit evidence for seven days before its scheduled purge. Metered against the separate
 * `post_assistant` quota. On a 429 the global upgrade dialog fires (we do NOT
 * suppress it) since this is its own plan limit.
 */
export async function assistantEdit(
  req: AssistantEditRequest,
  signal?: AbortSignal,
): Promise<AssistantEditResponse> {
  try {
    return await apiRequest<AssistantEditResponse>("/api/assistant/edit", {
      method: "POST",
      body: req,
      signal,
    });
  } finally {
    // Settled server-side on success and failure alike: the sidebar refetches.
    notifyCreditsSpent();
  }
}
