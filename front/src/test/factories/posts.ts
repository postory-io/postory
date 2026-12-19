/**
 * Post factories — the FE domain shape (camelCase), i.e. what
 * `transformPost()` produces and every component consumes.
 *
 * For the snake_case wire shape a service test needs, use
 * `factories/backend.ts` (`backendPost`, `backendPostMedia`). The two are
 * written independently ON PURPOSE: deriving one from the other would make any
 * test of the transform layer a tautology.
 */
import type {
  PartInput,
  Post,
  PostMedia,
  PostSegment,
  PostStatus,
  PerConnectionSettings,
} from "@/types/post";

import { backendIso, AT_DATE } from "../support/time";
import { uuid } from "../support/ids";

export function makePostMedia(overrides: Partial<PostMedia> = {}): PostMedia {
  const id = overrides.id ?? uuid();
  return {
    id,
    publicUrl: `https://media.test.postory/${id}.jpg`,
    mediaType: "image",
    mimeType: "image/jpeg",
    fileSize: 120_000,
    fileName: "photo.jpg",
    status: "uploaded",
    position: 0,
    uploadedAt: backendIso(AT_DATE),
    expiresAt: null,
    ...overrides,
  };
}

export const makeGifMedia = (o: Partial<PostMedia> = {}) =>
  makePostMedia({ mimeType: "image/gif", fileName: "loop.gif", ...o });

/** Default size is over the free plan's 100 MB video cap on purpose. */
export const makeVideoMedia = (fileSize = 120 * 1024 ** 2, o: Partial<PostMedia> = {}) =>
  makePostMedia({
    mediaType: "video",
    mimeType: "video/mp4",
    fileName: "clip.mp4",
    fileSize,
    ...o,
  });

export function makePostSegment(overrides: Partial<PostSegment> = {}): PostSegment {
  return {
    id: uuid(),
    content: "part two",
    media: [],
    ...overrides,
  };
}

export function makePost(overrides: Partial<Post> = {}): Post {
  return {
    id: uuid(),
    content: "hello world",
    segments: [],
    isThread: false,
    status: "draft" as PostStatus,
    model: null,
    socialConnectionId: null,
    socialConnectionPlatform: null,
    socialConnectionUsername: null,
    socialConnectionAvatarUrl: null,
    topicTag: null,
    communityId: null,
    shareWithFollowers: true,
    isGhost: false,
    perConnectionSettings: {},
    media: [],
    createdAt: backendIso(AT_DATE),
    updatedAt: backendIso(AT_DATE),
    eventDate: backendIso(AT_DATE),
    ...overrides,
  };
}

/**
 * A multi-part post. `parts[0]` becomes `content` + `media` (part 1 lives on
 * the post itself); parts 2..N become `segments`. That asymmetry is the single
 * most-missed detail in this domain, so the factory encodes it.
 */
export function makeThreadPost(
  parts: { content: string; media?: PostMedia[] }[] = [
    { content: "part one" },
    { content: "part two" },
  ],
  overrides: Partial<Post> = {},
): Post {
  const [first, ...rest] = parts;
  return makePost({
    isThread: true,
    content: first?.content ?? "part one",
    media: first?.media ?? [],
    segments: rest.map((p, i) =>
      makePostSegment({ content: p.content, media: p.media ?? [], id: `seg-${i + 2}` }),
    ),
    ...overrides,
  });
}

export function makePartInput(overrides: Partial<PartInput> = {}): PartInput {
  return { content: "part", mediaIds: [], ...overrides };
}

export function makePerConnectionSettings(
  overrides: Partial<PerConnectionSettings> = {},
): PerConnectionSettings {
  return {
    contentOverride: null,
    topicTag: null,
    communityId: null,
    shareWithFollowers: true,
    isGhost: false,
    ...overrides,
  };
}

/** A post already bound to one connection — the "edit an existing draft" case. */
export function makeConnectedPost(
  connectionId: string,
  platform = "x",
  overrides: Partial<Post> = {},
): Post {
  return makePost({
    socialConnectionId: connectionId,
    socialConnectionPlatform: platform,
    socialConnectionUsername: "tester",
    ...overrides,
  });
}
