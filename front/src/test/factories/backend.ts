/**
 * snake_case WIRE builders — what the API actually puts on the socket.
 *
 * These exist separately from the camelCase domain factories on purpose: the
 * service layer's whole job is `snake_case -> camelCase`, and deriving one
 * builder from the other would make every transform test a tautology. Write the
 * wire shape by hand, assert the domain shape by hand, and the mapping is
 * genuinely covered.
 *
 * Field-for-field mirrors of the `Backend*` interfaces in
 * `src/services/{posts,scheduled-posts,calendar}.ts`.
 */
import { backendIso, AT_DATE } from "../support/time";
import { uuid } from "../support/ids";

export interface WireMedia {
  id: string;
  public_url: string;
  media_type: "image" | "video" | "audio";
  mime_type: string;
  file_size: number;
  file_name: string;
  status: "pending" | "uploaded" | "removed";
  position: number;
  uploaded_at: string | null;
  expires_at: string | null;
  /** The live library file it came from or went into; null once that file is deleted. */
  asset_id?: string | null;
}

export function backendPostMedia(overrides: Partial<WireMedia> = {}): WireMedia {
  const id = overrides.id ?? uuid();
  return {
    id,
    public_url: `https://media.test.postory/${id}.jpg`,
    media_type: "image",
    mime_type: "image/jpeg",
    file_size: 120_000,
    file_name: "photo.jpg",
    status: "uploaded",
    position: 0,
    uploaded_at: backendIso(AT_DATE),
    expires_at: null,
    ...overrides,
  };
}

export interface WirePost {
  id: string;
  content: string;
  segments?: { id: string; content: string; media: WireMedia[] }[];
  is_thread?: boolean;
  status: string;
  model: string | null;
  social_connection_id: string | null;
  social_connection_platform: string | null;
  social_connection_username: string | null;
  social_connection_avatar_url: string | null;
  topic_tag: string | null;
  community_id: string | null;
  share_with_followers: boolean;
  is_ghost?: boolean;
  per_connection_settings?: Record<string, Record<string, unknown>>;
  media: WireMedia[];
  created_at: string;
  updated_at: string;
  event_date: string;
}

export function backendPost(
  overrides: Omit<Partial<WirePost>, "segments"> & {
    thread?: boolean;
    /** Either the real segment array, or a count as a shorthand. */
    segments?: number | WirePost["segments"];
  } = {},
): WirePost {
  const { thread, segments, ...rest } = overrides;
  const segmentCount = typeof segments === "number" ? segments : undefined;
  const resolvedSegments =
    segmentCount !== undefined
      ? Array.from({ length: segmentCount }, (_, i) => ({
          id: `seg-${i + 2}`,
          content: `part ${i + 2}`,
          media: [] as WireMedia[],
        }))
      : (segments as WirePost["segments"]);
  return {
    id: uuid(),
    content: "hello world",
    segments: resolvedSegments ?? [],
    is_thread: thread ?? (resolvedSegments?.length ?? 0) > 0,
    status: "draft",
    model: null,
    social_connection_id: null,
    social_connection_platform: null,
    social_connection_username: null,
    social_connection_avatar_url: null,
    topic_tag: null,
    community_id: null,
    share_with_followers: true,
    is_ghost: false,
    per_connection_settings: {},
    media: [],
    created_at: backendIso(AT_DATE),
    updated_at: backendIso(AT_DATE),
    event_date: backendIso(AT_DATE),
    ...rest,
  };
}

export interface WireScheduledPost {
  id: string;
  post_id: string;
  social_connection_id: string;
  user_id: string;
  scheduled_at: string;
  status: string;
  mode: "auto" | "reminder";
  retry_count: number;
  failure_code: string | null;
  published_at: string | null;
  platform_post_id: string | null;
  platform_post_url: string | null;
  next_retry_at: string | null;
  cancel_requested_at: string | null;
  created_at: string;
  updated_at: string;
  post_content: string | null;
  post_parts?: string[];
  is_thread?: boolean;
  platform_post_ids?: string[];
  published_part_count?: number;
  post_topic_tag: string | null;
  post_community_id: string | null;
  post_share_with_followers: boolean;
  post_is_ghost?: boolean;
  post_media: WireMedia[];
  post_segments?: { content: string; media: WireMedia[] }[];
  social_connection_platform: string | null;
  social_connection_username: string | null;
  social_connection_avatar_url: string | null;
}

export function backendScheduledPost(
  overrides: Partial<WireScheduledPost> = {},
): WireScheduledPost {
  return {
    id: uuid(),
    post_id: uuid(),
    social_connection_id: uuid(),
    user_id: uuid(),
    scheduled_at: backendIso(AT_DATE),
    status: "pending",
    mode: "auto",
    retry_count: 0,
    failure_code: null,
    published_at: null,
    platform_post_id: null,
    platform_post_url: null,
    next_retry_at: null,
    cancel_requested_at: null,
    created_at: backendIso(AT_DATE),
    updated_at: backendIso(AT_DATE),
    post_content: "hello world",
    post_parts: ["hello world"],
    is_thread: false,
    platform_post_ids: [],
    published_part_count: 0,
    post_topic_tag: null,
    post_community_id: null,
    post_share_with_followers: true,
    post_is_ghost: false,
    post_media: [],
    post_segments: [],
    social_connection_platform: "x",
    social_connection_username: "tester",
    social_connection_avatar_url: null,
    ...overrides,
  };
}
