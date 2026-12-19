import { createHash } from "node:crypto";
import { readFileSync, statSync } from "node:fs";
import { join } from "node:path";

/**
 * The home loops' fixed slots, where the motion designer delivers:
 * `public/videos/home/<name>.{webm,mp4,webp}` — 16:10 for the cards
 * (chatgpt, claude, agent, create). The week (schedule-week) and the tabs' loops are 16:9: way-chatgpt|claude|workflow|agent (AI_SLOTS) and
 * ai-posts|images|carousels|videos (CREATE_SLOTS), read through `homeMediaFirst`
 * with an older capture behind some of them. Any slot may have a vertical phone cut
 * beside it, `<name>-mobile.*` (9:16; on a phone the wide app
 * window is unreadable), carried as `mobile` and played by HomeLoop on phones.
 *
 * Server only: it reports the files that exist, read at render (build time for
 * the prerendered `/`; `public/` sits in the cwd in dev and in the standalone
 * image), so a slot not delivered yet requests nothing and draws an empty frame.
 *
 * Each URL carries `?v=<content hash>`: `next.config.ts` serves these files
 * `immutable` for a year, so a file replaced under the same name would never be
 * refetched by a browser that saw the old one. The hash is memoised per path,
 * keyed by size and mtime, so a replacement under a running dev server shows too.
 */
export interface LoopMedia {
  poster?: string;
  webm?: string;
  mp4?: string;
  /** The loop's vertical (9:16) phone cut, `<name>-mobile.*`, when delivered: HomeLoop plays it on phones. */
  mobile?: Omit<LoopMedia, "mobile">;
}

const DIR = "videos/home";

const versions = new Map<string, { key: string; v: string }>();

/** First 10 hex of the file's sha1, or undefined when there is no such file. */
function mediaVersion(path: string): string | undefined {
  let key: string;
  try {
    const st = statSync(path);
    if (!st.isFile()) return undefined;
    key = `${st.size}:${st.mtimeMs}`;
  } catch {
    return undefined;
  }
  const hit = versions.get(path);
  if (hit?.key === key) return hit.v;
  const v = createHash("sha1").update(readFileSync(path)).digest("hex").slice(0, 10);
  versions.set(path, { key, v });
  return v;
}

function files(name: string, root: string): Omit<LoopMedia, "mobile"> {
  const pick = (ext: string) => {
    const v = mediaVersion(join(root, DIR, `${name}.${ext}`));
    return v ? `/${DIR}/${name}.${ext}?v=${v}` : undefined;
  };
  return { poster: pick("webp"), webm: pick("webm"), mp4: pick("mp4") };
}

export function homeMedia(name: string, root: string = join(process.cwd(), "public")): LoopMedia {
  const media: LoopMedia = files(name, root);
  const mobile = files(`${name}-mobile`, root);
  if (mobile.poster || mobile.webm || mobile.mp4) media.mobile = mobile;
  return media;
}

/**
 * The first of `names` that has any file — a new slot the motion designer has
 * still to deliver (`home/way-agent`), then the loop that stands in for it now.
 */
export function homeMediaFirst(names: readonly string[], root?: string): LoopMedia {
  for (const name of names) {
    const media = homeMedia(name, root);
    if (media.poster || media.webm || media.mp4) return media;
  }
  return {};
}
