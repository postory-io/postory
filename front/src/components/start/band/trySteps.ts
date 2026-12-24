import type { MessageDescriptor } from "react-intl";

import type { BandMessage } from "./board";
import type { HomeSetup } from "./setupSteps";

/** The same examples drive Home and Setup. IDs, sends, hides and attachments are shared. */
export type TryStepId =
  | "youtube"
  | "posts"
  | "thread"
  | "article"
  | "schedule"
  | "plan"
  | "thumbnail"
  | "image"
  | "carousel"
  | "script"
  | "character"
  | "video"
  | "repurpose"
  | "change"
  | "upscale";

export type TryChapterId = "write" | "visuals" | "video" | "edit";

export interface TryChapter {
  id: TryChapterId;
  title: MessageDescriptor;
}

export const TRY_CHAPTERS: readonly TryChapter[] = [
  { id: "write", title: { id: "start.band.try.chapter.write.title", defaultMessage: "Posts & planning" } },
  { id: "visuals", title: { id: "start.band.try.chapter.visuals.title", defaultMessage: "Images" } },
  { id: "video", title: { id: "start.band.try.chapter.video.title", defaultMessage: "Videos" } },
  { id: "edit", title: { id: "start.band.try.chapter.edit.title", defaultMessage: "Video tools" } },
];

/** A local file sent with its example. */
export interface TryRef {
  url: `/try/${string}` | `/images/landing/${string}`;
  name: string;
  type: "image/jpeg" | "image/webp" | "video/mp4";
}

/** Real inputs and results in public/try and tryContent.ts. */
export type TryArt =
  | { kind: "from-photo"; photo: string; poster: string; loop: string }
  | { kind: "image"; src: string; photo: string }
  | { kind: "film"; clip: "ugc" | "vlog" }
  | { kind: "slides"; slides: readonly TryRef[] }
  | { kind: "notes" }
  | { kind: "thread" }
  | { kind: "article" }
  | { kind: "thumb"; result: string }
  | { kind: "calendar" }
  | { kind: "youtube"; thumb: string }
  | { kind: "compare"; before: string; after: string; labels: "resolution" | "edit"; focus: string; ask?: MessageDescriptor }
  | { kind: "captions"; poster: string; loop: string }
  | { kind: "doc"; variant: "plan" };

/** A step's chat settings: the format pill's post type (`back/app/services/post_formats.py`), the image shape. */
export interface TrySettings {
  postType?: "thread" | "listicle" | "one_liner";
  /** `cheapest`: the model that makes it for the least, not the default one (a first video within a small balance). */
  video?: { kind: "change" | "upscale" | "generate"; seconds: number; cheapest?: boolean };
  aspect?: "1:1" | "4:5" | "9:16" | "16:9";
}

export interface TryStep {
  id: TryStepId;
  chapter: TryChapterId;
  title: MessageDescriptor;
  line: MessageDescriptor;
  prompt: BandMessage;
  /** The part of the prompt the user makes their own, selected on seed (a topic, a link). */
  select?: MessageDescriptor;
  art: TryArt;
  refs?: readonly TryRef[];
  /**
   * The chat settings its ask runs with, set as it goes in ("…"):
   * the post format (a thread), the image shape. Unset ones go back to the
   * defaults, so one step's thread never stays on for the next.
   */
  settings?: TrySettings;
  /** This user already made that kind of thing (the setup read's facts): the step is done. */
  made?: (setup: HomeSetup) => boolean;
  /** Its Hide's key (`start_hidden_<key>`): the "Create with AI" card's key it replaces, so an old close holds. */
  dismissKey: string;
}


const ME: TryRef = { url: "/try/me-photo.jpg", name: "me.jpg", type: "image/jpeg" };
const LIP_GLOSS: TryRef = { url: "/try/lip-gloss.jpg", name: "lip-gloss.jpg", type: "image/jpeg" };
const SERUM: TryRef = { url: "/try/serum.jpg", name: "serum.jpg", type: "image/jpeg" };

const OCEAN: readonly TryRef[] = [
  { url: "/try/barrel.jpg", name: "wave.jpg", type: "image/jpeg" },
  { url: "/try/reef.jpg", name: "reef.jpg", type: "image/jpeg" },
  { url: "/images/landing/blue-depths.webp", name: "whale.webp", type: "image/webp" },
];

/** What the composer takes from a step. */
export type TryAsk = Pick<TryStep, "prompt" | "select" | "refs" | "settings"> & { id: string };

/**
 * Asks only a link opens (`/app?try=<id>`), on no board and in no list. `first-video`: a person who came for a video
 * lands on one they can send as it is — no files, one press, the cheapest model.
 */
export const ARRIVAL_ASKS: readonly TryAsk[] = [
  {
    id: "first-video",
    prompt: {
      id: "start.arrival.first_video.prompt",
      defaultMessage: "Make a 6-second vertical video: a golden retriever puppy runs toward the camera along a beach at sunset, in slow motion, with the sound of waves.",
    },
    settings: { video: { kind: "generate", seconds: 6, cheapest: true } },
  },
];

/** Ready-to-send briefs. A media example carries its own inputs into the composer. */
export const TRY_STEPS: readonly TryStep[] = [
  // Write and schedule: what the agent does with what a user already has, first.
  {
    id: "youtube",
    chapter: "write",
    title: { id: "start.band.try.step.youtube.title", defaultMessage: "From YouTube to an X thread" },
    line: { id: "start.band.try.step.youtube.line", defaultMessage: "Give Postory a link and ask for three posts." },
    prompt: {
      id: "start.band.try.step.youtube.prompt",
      defaultMessage: "Turn this YouTube video into a 3-post X thread: https://www.youtube.com/watch?v=GzIck-b40DQ",
    },
    art: { kind: "youtube", thumb: "/try/yt-premium.webp" },
    settings: { postType: "thread" },
    made: (s) => s.studio_link_used === true,
    dismissKey: "try_youtube",
  },
  {
    id: "posts",
    chapter: "write",
    title: { id: "start.band.try.step.posts.title", defaultMessage: "Launch a collection from notes" },
    line: { id: "start.band.try.step.posts.line", defaultMessage: "Turn a few launch details into an Instagram caption." },
    prompt: {
      id: "start.band.try.step.posts.prompt",
      defaultMessage:
        "Write a short Instagram launch caption for the attached campaign photo. My notes: First Light, our first ski collection. The red puffer comes in a run of 100. Friday, 8 am. Online only. Open with a line about catching the first lift.",
    },
    art: { kind: "notes" },
    refs: [{ url: "/images/landing/alpine.webp", name: "first-light.webp", type: "image/webp" }],
    dismissKey: "try_write_post",
  },
  {
    id: "thread",
    chapter: "write",
    title: { id: "start.band.try.step.thread.title", defaultMessage: "Turn a story into an X thread" },
    line: { id: "start.band.try.step.thread.line", defaultMessage: "Split a runner’s race diary into five posts." },
    prompt: {
      id: "start.band.try.step.thread.prompt",
      defaultMessage:
        "Write a five-post X thread in the first person from my race notes. At mile 18 I was ready to drop out of my first trail marathon. I texted my sister. Her reply: just get to that next tree. I ran from tree to tree for eight miles. She was waiting at the finish. Save the text message for the second post.",
    },
    art: { kind: "thread" },
    settings: { postType: "thread" },
    dismissKey: "try_thread",
  },
  {
    id: "article",
    chapter: "write",
    title: { id: "start.band.try.step.article.title", defaultMessage: "Share an article on LinkedIn" },
    line: { id: "start.band.try.step.article.line", defaultMessage: "Pull three takeaways from a founder’s essay." },
    prompt: {
      id: "start.band.try.step.article.prompt",
      defaultMessage: "Turn this article into a LinkedIn post with three takeaways: https://paulgraham.com/ds.html",
    },
    art: { kind: "article" },
    dismissKey: "try_article",
  },
  {
    id: "schedule",
    chapter: "write",
    title: { id: "start.band.try.schedule.title", defaultMessage: "Schedule tomorrow’s post" },
    line: { id: "start.band.try.step.schedule.line", defaultMessage: "Pick a time to reveal a new fragrance." },
    prompt: {
      id: "start.band.try.step.schedule.prompt",
      defaultMessage:
        "Write a short teaser for the launch of our first fragrance, Solar, with notes of bitter orange and amber. Use the attached photo. Schedule the post for tomorrow at 9 am.",
    },
    art: { kind: "calendar" },
    refs: [{ url: "/images/landing/citrus.webp", name: "solar.webp", type: "image/webp" }],
    made: (s) => s.studio_scheduled === true || s.first_post === true,
    dismissKey: "try_schedule",
  },
  {
    id: "plan",
    chapter: "write",
    title: { id: "start.band.try.step.plan.title", defaultMessage: "Plan a week of posts" },
    line: { id: "start.band.try.step.plan.line", defaultMessage: "Build a five-day campaign for a trail race." },
    prompt: {
      id: "start.band.try.step.plan.prompt",
      defaultMessage:
        "Plan five social posts for next week leading up to our Saturday trail race. Give each day a different angle: the route, the runners, a gear checklist, the last hill, and where to meet. Pick the best time for each.",
    },
    art: { kind: "doc", variant: "plan" },
    // The board's old "Plan your week with the agent" tile's key: who closed it there closed this.
    dismissKey: "try_plan",
  },
  // Photos: a creator's thumbnail, then the product shots, from one photo each.
  {
    id: "thumbnail",
    chapter: "visuals",
    title: { id: "start.band.try.step.thumbnail.title", defaultMessage: "Design a YouTube thumbnail" },
    line: { id: "start.band.try.step.thumbnail.line", defaultMessage: "Pair a portrait with a headline for a travel vlog." },
    prompt: {
      id: "start.band.try.step.thumbnail.prompt",
      defaultMessage:
        "Make a 16:9 YouTube thumbnail for my video \"I moved to Lisbon for 30 days\" from the photo of me I attach: me and the yellow tram on the right, the title in big bold letters on the left",
    },
    art: { kind: "thumb", result: "/try/thumbnail.webp" },
    settings: { aspect: "16:9" },
    refs: [ME],
    dismissKey: "try_thumbnail",
  },
  {
    id: "image",
    chapter: "visuals",
    title: { id: "start.band.try.step.image.title", defaultMessage: "Restyle a product photo" },
    line: { id: "start.band.try.step.image.line", defaultMessage: "Put the same lip gloss in a seaside scene." },
    prompt: {
      id: "start.band.try.step.image.prompt",
      defaultMessage:
        "Make a 4:5 Instagram photo with the lip gloss I attach: a red-haired woman putting it on in the side mirror of an old convertible by the sea, wind in her hair, golden hour, a real phone photo, the tube exactly as in my photo",
    },
    art: { kind: "image", photo: LIP_GLOSS.url, src: "/try/lip-gloss-car.webp" },
    settings: { aspect: "4:5" },
    refs: [LIP_GLOSS],
    made: (s) => s.studio_image_made === true,
    dismissKey: "try_image",
  },
  {
    id: "carousel",
    chapter: "visuals",
    title: { id: "start.band.try.carousel.title", defaultMessage: "Make an Instagram carousel" },
    line: { id: "start.band.try.step.carousel.line", defaultMessage: "Swipe through three photos, then try them in chat." },
    prompt: {
      id: "start.band.try.step.carousel.prompt",
      defaultMessage: "Make an Instagram photo carousel with these three photos in order: the surfer inside the wave, the reef from above, then the whale. Keep the photos intact. Write one short caption about seeing the ocean from three angles.",
    },
    art: { kind: "slides", slides: OCEAN },
    refs: OCEAN,
    dismissKey: "try_carousel",
  },
  {
    id: "video",
    chapter: "video",
    title: { id: "start.band.try.video.title", defaultMessage: "Make a UGC ad from a photo" },
    line: { id: "start.band.try.step.video.line", defaultMessage: "Turn a product shot into a creator demo for Reels." },
    prompt: {
      id: "start.band.try.step.video.prompt",
      defaultMessage: "Make a 15-second vertical UGC ad for Reels using Photo 1 as the product reference. A woman in her bathroom shows the serum to the camera, applies a drop and talks through her routine. Keep the label and bottle exactly as shown.",
    },
    art: { kind: "from-photo", photo: "/try/serum.webp", poster: "/try/serum-ugc.webp", loop: "/try/serum-ugc" },
    refs: [SERUM],
    settings: { video: { kind: "generate", seconds: 15 } },
    made: (s) => s.studio_video_made === true,
    dismissKey: "try_video",
  },
  {
    id: "script",
    chapter: "video",
    title: { id: "start.band.try.script.title", defaultMessage: "Script a travel vlog" },
    line: { id: "start.band.try.step.script.line", defaultMessage: "Plan the opening shot, dialogue and sound." },
    prompt: {
      id: "start.band.try.step.script.prompt",
      defaultMessage:
        "Write a 10-second selfie vlog script at an erupting volcano. Open with “Day four, and that just woke up behind me!” Include shot timing, dialogue and natural sound. End on a shot of the lava fountain.",
    },
    art: { kind: "film", clip: "vlog" },
    dismissKey: "try_script",
  },
  {
    id: "character",
    chapter: "video",
    title: { id: "start.band.try.character.title", defaultMessage: "Create a recurring character" },
    line: { id: "start.band.try.step.character.line", defaultMessage: "Give your next UGC clips a recognizable face." },
    prompt: {
      id: "start.band.try.step.character.prompt",
      defaultMessage:
        "Create a recurring character for my UGC videos: a woman in her twenties with red hair, freckles, silver hoops, glossy red lips and a red fur coat. Film her close up on a phone at night, with the flash on.",
    },
    art: { kind: "film", clip: "ugc" },
    settings: { aspect: "9:16" },
    made: (s) => s.character_made === true,
    dismissKey: "try_character",
  },
  // Video tools: the extras, last.
  {
    id: "repurpose",
    chapter: "edit",
    title: { id: "start.band.try.repurpose.title", defaultMessage: "Write captions for a clip" },
    line: { id: "start.band.try.step.repurpose.line", defaultMessage: "Adapt one travel clip for TikTok, Instagram and X." },
    prompt: {
      id: "start.band.try.step.repurpose.prompt",
      defaultMessage: "Turn the video I attach into posts for TikTok, Instagram Reels and X: a caption with hashtags for each",
    },
    art: { kind: "captions", poster: "/try/lisbon-reel.webp", loop: "/try/lisbon-reel" },
    refs: [{ url: "/try/lisbon-reel-clip.mp4", name: "lisbon-reel.mp4", type: "video/mp4" }],
    dismissKey: "try_repurpose",
  },
  {
    id: "change",
    chapter: "edit",
    title: { id: "start.band.try.change.title", defaultMessage: "Edit a video with words" },
    line: { id: "start.band.try.step.change.line", defaultMessage: "Turn the boat red without changing the water." },
    prompt: {
      id: "start.band.try.step.change.prompt",
      defaultMessage: "Edit Video 1. Change the paper boat from white to bright red. Keep the water, reflections, camera movement and timing unchanged.",
    },
    art: {
      kind: "compare",
      before: "/try/paper-boat.webp",
      after: "/try/paper-boat-red.webp",
      labels: "edit",
      focus: "50% 50%",
      ask: { id: "start.band.try.step.change.ask", defaultMessage: "Make the paper boat bright red" },
    },
    settings: { video: { kind: "change", seconds: 3.04 } },
    refs: [{ url: "/try/paper-boat.mp4", name: "paper-boat.mp4", type: "video/mp4" }],
    dismissKey: "try_change",
  },
  {
    id: "upscale",
    chapter: "edit",
    title: { id: "start.band.try.upscale.title", defaultMessage: "Sharpen a video to 1080p" },
    line: { id: "start.band.try.step.upscale.line", defaultMessage: "Drag to compare the same frame at 640p and 1080p." },
    prompt: { id: "start.band.upscale_prompt", defaultMessage: "Upscale the video I attach to 1080p" },
    art: { kind: "compare", before: "/try/neon-run-640.webp", after: "/try/neon-run-1080.webp", labels: "resolution", focus: "50% 25%" },
    settings: { video: { kind: "upscale", seconds: 4.096 } },
    refs: [{ url: "/try/neon-run-640.mp4", name: "neon-run-640.mp4", type: "video/mp4" }],
    dismissKey: "try_upscale",
  },
];

/** A step's state for this user: done (asked, or made), skipped (closed), or open. */
export type TryState = "done" | "skipped" | "open";

/** What the step states read: the `start_tried_` ids, the hidden keys, the setup read (null: not read). */
export interface TryFacts {
  tried: ReadonlySet<string>;
  hidden: ReadonlyMap<string, number | null>;
  setup: HomeSetup | null;
}

export function tryState(step: TryStep, facts: TryFacts): TryState {
  if (facts.tried.has(step.id) || (facts.setup && step.made?.(facts.setup))) return "done";
  return facts.hidden.has(step.dismissKey) ? "skipped" : "open";
}

/** Where "Try Postory" stands: every step with its state, the count tried, and the open ones in order. */
export interface TryProgress {
  steps: { step: TryStep; state: TryState; n: number }[];
  done: number;
  total: number;
  open: TryStep[];
}

export function tryProgress(facts: TryFacts, steps: readonly TryStep[] = TRY_STEPS): TryProgress {
  const rows = steps.map((step, index) => ({ step, state: tryState(step, facts), n: index + 1 }));
  return {
    steps: rows,
    done: rows.filter((r) => r.state === "done").length,
    total: rows.filter((r) => r.state !== "skipped").length,
    open: rows.filter((r) => r.state === "open").map((r) => r.step),
  };
}

/** Setup keeps even skipped examples available for another try. */
export function tryChapters(progress: TryProgress) {
  return TRY_CHAPTERS.map((chapter) => {
    const rows = progress.steps.filter((r) => r.step.chapter === chapter.id);
    return {
      chapter,
      rows,
      done: rows.filter((r) => r.state === "done").length,
      total: rows.filter((r) => r.state !== "skipped").length,
    };
  }).filter((c) => c.rows.length);
}

/** Show a mix on first visit. Filtering returns to the order in Setup. */
const FEATURED: readonly TryStepId[] = ["posts", "carousel", "character", "youtube", "image", "plan", "video", "thread", "schedule", "thumbnail", "script", "article"];

export function examplesFor(open: TryStep[], topic: TryChapterId | "all"): TryStep[] {
  if (topic !== "all") return open.filter((step) => step.chapter === topic);
  const first = FEATURED.flatMap((id) => open.filter((step) => step.id === id));
  return [...first, ...open.filter((step) => !FEATURED.includes(step.id))];
}

/** The flag a sent ask writes: the step is done (`PATCH /api/auth/onboarding/flag/start_tried_<id>`). */
export function triedFlag(id: string): string {
  return `start_tried_${id.replace(/-/g, "_")}`;
}

/** The step ids a user's `onboarding_checklist` marks as tried. */
export function triedSteps(checklist: Record<string, unknown> | null | undefined): Set<string> {
  const ids = new Set<string>();
  for (const step of TRY_STEPS) if (checklist?.[triedFlag(step.id)]) ids.add(step.id);
  return ids;
}

export function isTryStep(id: string): id is TryStepId {
  return TRY_STEPS.some((s) => s.id === id);
}
