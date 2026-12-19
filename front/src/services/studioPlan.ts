/**
 * The Studio work panel's Plan tab: the chat accounts' week —
 * free posting slots, scheduled posts and dated drafts, this chat's marked.
 * `GET /api/sessions/{id}/plan`.
 */
import { apiRequest } from "./api";
import type { components } from "@/types/api.generated";
import { mediaKindOf } from "@/lib/mediaTypes";
import type { CalendarMedia, CalendarPostItem } from "@/types/calendar";

/** The shapes `components/studio/workspace/types.ts` takes (`PlanItemView`,
 * `StudioAccountRef`), declared here so a service imports no UI module. */
export interface PlanAccount {
  id: string;
  platform: string;
  platform_username: string | null;
  platform_display_name: string | null;
  platform_avatar_url: string | null;
}

export type PlanKind = "slot" | "scheduled" | "draft";

type BackendPlanItem = Pick<components["schemas"]["PlanItem"], "id" | "kind" | "connection_id" | "at">
  & Partial<components["schemas"]["PlanItem"]>;

interface BackendSessionPlan {
  start: string;
  end: string;
  accounts: PlanAccount[];
  items: BackendPlanItem[];
  group_items?: BackendPlanItem[];
  group_accounts?: PlanAccount[];
  slots_off?: string[];
  disconnected?: number;
  chat_first_at?: string | null;
  next_at?: string | null;
}

/** What a row says of its post, in a Calendar item's fields: the files, who made it, its exact status. */
export type PlanRowFacts = Partial<Pick<
  CalendarPostItem,
  "media" | "mode" | "failureCode" | "mediaReason" | "publishedPartCount" | "deliveryStage" | "nextPart" | "platformDeleted"
  | "tiktokInbox" | "createdVia" | "clientKind" | "clientLabel"
>> & {
  /** A failure the account got later. */
  superseded?: boolean;
};

/** A Plan item with what a move needs: its delivery (or none for a dated draft). */
export interface SessionPlanItem extends PlanRowFacts {
  id: string;
  kind: PlanKind;
  accountId: string;
  at: string;
  text?: string;
  fromThisChat?: boolean;
  postId?: string;
  scheduledPostId: string | null;
  status: string | null;
}

export interface SessionPlan {
  start: string;
  end: string;
  accounts: PlanAccount[];
  items: SessionPlanItem[];
  /** The shown posts' rows at the same time on accounts outside the plan; none: not told (a card does not move). */
  groupItems?: SessionPlanItem[];
  groupAccounts?: PlanAccount[];
  /** The plan's accounts whose posting slots are off. */
  slotsOff?: string[];
  /** How many of the chat's accounts are no longer connected. */
  disconnected?: number;
  /** This chat's first delivery or dated draft at or after `start`, however far ahead; null: none. */
  chatFirstAt: string | null;
  /** Any chat's first post on these accounts from now on: an empty week opens on its week. */
  nextAt: string | null;
}

function toMedia(m: components["schemas"]["PlanMedia"]): CalendarMedia {
  return {
    url: m.url,
    mediaType: mediaKindOf(m.media_type, m.mime_type),
    ...(m.mime_type === "image/gif" ? { gif: true as const } : {}),
    ...(m.duration_seconds ? { durationSeconds: m.duration_seconds } : {}),
    ...(m.width && m.height ? { width: m.width, height: m.height } : {}),
  };
}

function toItem(item: BackendPlanItem): SessionPlanItem {
  return {
    id: item.id,
    kind: item.kind,
    accountId: item.connection_id,
    at: item.at,
    text: item.text ?? undefined,
    fromThisChat: !!item.from_this_chat,
    postId: item.post_id ?? undefined,
    scheduledPostId: item.scheduled_post_id ?? null,
    status: item.status ?? null,
    media: item.media?.length ? item.media.map(toMedia) : undefined,
    mode: item.mode === "reminder" ? "reminder" : "auto",
    failureCode: item.failure_code ?? null,
    mediaReason: item.media_reason ?? null,
    publishedPartCount: item.published_part_count ?? 0,
    deliveryStage: (item.delivery_stage ?? undefined) as PlanRowFacts["deliveryStage"],
    nextPart: item.next_part ?? undefined,
    platformDeleted: !!item.platform_deleted,
    superseded: !!item.superseded,
    tiktokInbox: !!item.tiktok_inbox,
    createdVia: item.created_via ?? null,
    clientKind: (item.client_kind ?? null) as PlanRowFacts["clientKind"],
    clientLabel: item.client_label ?? null,
  };
}

export async function fetchSessionPlan(
  sessionId: string,
  options: { start: string; days?: number; signal?: AbortSignal; connectionIds?: string[] },
): Promise<SessionPlan> {
  const query = new URLSearchParams({ start: options.start, days: String(options.days ?? 7) });
  // Accounts to show; absent, the chat's own.
  for (const id of options.connectionIds ?? []) query.append("connection_ids", id);
  const raw = await apiRequest<BackendSessionPlan>(`/api/sessions/${sessionId}/plan?${query}`, { method: "GET", signal: options.signal });
  return {
    start: raw.start,
    end: raw.end,
    accounts: raw.accounts,
    chatFirstAt: raw.chat_first_at ?? null,
    nextAt: raw.next_at ?? null,
    items: raw.items.map(toItem),
    groupItems: raw.group_items?.map(toItem),
    groupAccounts: raw.group_accounts ?? [],
    slotsOff: raw.slots_off ?? [],
    disconnected: raw.disconnected ?? 0,
  };
}

/** The time a board card's Queue takes: one for every account (`at`), else each account's own. */
export interface QueueTime {
  /** The one time every account takes; null when they differ, or none has a slot. */
  at: string | null;
  /** Each account's time (an account with no slot is left out: the queue refuses it). */
  times: { connectionId: string; at: string }[];
}

/**
 * The time a board card's Queue would take now, by the rule the queue turn runs
 * (`schedule_queue.queue_time`, its next-slot fallback resolved per account as the
 * schedule does).
 * `GET /api/sessions/{id}/posts/{post_id}/queue-time`.
 */
export async function fetchQueueTime(
  sessionId: string,
  postId: string,
  connectionIds: readonly string[],
  signal?: AbortSignal,
): Promise<QueueTime> {
  const query = new URLSearchParams();
  for (const id of connectionIds) query.append("connection_ids", id);
  const raw = await apiRequest<{ at?: string | null; times?: { connection_id: string; at: string }[] } | null>(
    `/api/sessions/${sessionId}/posts/${encodeURIComponent(postId)}/queue-time?${query}`,
    { method: "GET", signal },
  );
  // Only a real answer is one: the click sends on it (CardQueueButton fails closed).
  if (!raw || !Array.isArray(raw.times)) throw new Error("queue-time: no times in the answer");
  return { at: raw.at ?? null, times: raw.times.map((t) => ({ connectionId: t.connection_id, at: t.at })) };
}
