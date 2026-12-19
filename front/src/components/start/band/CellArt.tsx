"use client";

import Image from "next/image";
import { Play } from "lucide-react";
import { useIntl, type MessageDescriptor } from "react-intl";

import { PlatformBadge } from "@/components/ui/platform-badge";
import { NetworkPostCard } from "@/components/post/network-card/NetworkPostCard";
import type { NetworkPost } from "@/components/post/network-card/types";
import { MoveChips, PlanWeek, VERSIONS } from "@/components/start/gallery/AgentTaskCard";

import type { PanelArt } from "./board";

/** Each version in a few words, for a cell too small for the networks' cards. */
const SHORT: Record<string, MessageDescriptor> = {
  x: { id: "start.band.art.versions.x", defaultMessage: "Open at 7 AM ☕" },
  threads: { id: "start.band.art.versions.threads", defaultMessage: "Open at 7 AM ☕" },
  bluesky: { id: "start.band.art.versions.bluesky", defaultMessage: "Open at 7 AM ☕" },
};

/** The gallery's café (g-a6's author), whose one piece of news the agent wrote for each network. */
const CAFE = { name: "Harbor Bakery", handle: "harborbakery", avatarUrl: "/images/app/showcase/avatars/harbor-bakery.webp", brand: true };
const CAFE_STATS = [
  { replies: 18, reposts: 9, likes: 214, views: 4100 },
  { replies: 26, reposts: 7, likes: 341 },
  { replies: 11, reposts: 14, likes: 187 },
];

/**
 * a6: the café's one piece of news as each network shows it, X, Threads and
 * Bluesky's own cards (the gallery's) on a warm ground: one under the other,
 * side by side where the cell is wide, or (a short cell) each mark beside its words.
 */
function VersionsArt() {
  const intl = useIntl();
  const time = intl.formatNumber(2, { style: "unit", unit: "hour", unitDisplay: "narrow" });
  return (
    <span className="sb-vers">
      {/* A small cell: each network's mark beside its version in a few words. */}
      <ul className="sb-vers-rows">
        {VERSIONS.map((v) => (
          <li key={v.platform}>
            <PlatformBadge platform={v.platform} size={16} />
            <span>{intl.formatMessage(SHORT[v.platform])}</span>
          </li>
        ))}
      </ul>
      {VERSIONS.map((v, i) => {
        const post: NetworkPost = {
          platform: v.platform,
          author: CAFE,
          parts: [{ content: intl.formatMessage(v.text), media: [], kind: "thread" }],
          link: null,
          stats: CAFE_STATS[i],
          time,
        };
        return (
          <span key={v.platform} className="sb-vers-item" data-i={i}>
            {/* A real post wears no network mark: ours sits outside its frame, as the gallery names a card's network under it. */}
            <PlatformBadge platform={v.platform} size={26} className="sb-vers-mark" />
            <span className="sb-vers-card">
              <span className="sb-vers-fade">
                <NetworkPostCard post={post} />
              </span>
            </span>
          </span>
        );
      })}
    </span>
  );
}

/**
 * A cell's visual: what its message makes, as a believable result — the
 * networks' own post cards, an Analytics answer, next week's calendar, a
 * moved post — or a showcase photo with a video's play mark or a post over it.
 */
export function CellArt({ art }: { art: PanelArt }) {
  const intl = useIntl();
  if ("photo" in art) {
    return (
      <span className="sb-art" data-art="photo" aria-hidden>
        {/* A cell is drawn up to ~700px wide (two cells across a 1920 panel): the 720px showcase file covers it at 1x. */}
        <Image src={art.photo} alt="" fill loading="eager" sizes="(min-width: 640px) 50vw, 60vw" className="sb-art-img" />
        {art.badge === "video" && (
          <span className="sb-art-play">
            <Play size={11} fill="currentColor" strokeWidth={0} />
          </span>
        )}
        {art.badge === "post" && (
          <span className="sb-art-post">
            <Image src="/images/app/showcase/avatars/elsie-moreau.webp" alt="" width={20} height={20} />
            <span>{intl.formatMessage({ id: "start.band.art.post", defaultMessage: "The harbor at dawn, day 12" })}</span>
          </span>
        )}
      </span>
    );
  }
  return (
    <span className="sb-art" data-art={art.result} aria-hidden>
      {art.result === "versions" && <VersionsArt />}
      {(art.result === "plan" || art.result === "move") && (
        <span className="sb-sheet">
          {art.result === "plan" ? <PlanWeek /> : <MoveChips platform={art.platform ?? "x"} />}
        </span>
      )}
    </span>
  );
}
