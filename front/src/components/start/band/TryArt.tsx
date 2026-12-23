"use client";

import { useState } from "react";
import { CalendarDays, Link2 } from "lucide-react";
import { useIntl } from "react-intl";

import { clipFiles, VIDEO_CLIPS } from "@/components/features/video-hero/clips";
import { InstagramCarousel, InstagramDots } from "@/components/post/network-card/InstagramCarousel";
import type { PostMedia } from "@/types/post";
import { HomeLoop } from "@/components/landing/home/HomeLoop";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { VerifiedBadge } from "@/components/ui/verified-badge";

import {
  TRY_ARTICLE, TRY_AUTHORS, TRY_CALENDAR, TRY_CAPTIONS, TRY_NOTES,
  TRY_PLAN, TRY_SCRIPT, TRY_THREAD, TRY_YOUTUBE,
} from "./tryContent";
import type { TryArt as Art } from "./trySteps";

function Photo({ src, alt = "" }: { src: string; alt?: string }) {
  // eslint-disable-next-line @next/next/no-img-element -- small local WebP previews
  return <img src={src} alt={alt} loading="lazy" decoding="async" draggable={false} />;
}

/** Show the source at the edge, with the result as the main image. */
function Original({ src }: { src: string }) {
  const intl = useIntl();
  return (
    <figure className="ta-source">
      <Photo src={src} />
      <figcaption>{intl.formatMessage({ id: "start.band.try.art.original", defaultMessage: "Original" })}</figcaption>
    </figure>
  );
}

function Compare({ art }: { art: Extract<Art, { kind: "compare" }> }) {
  const intl = useIntl();
  const [at, setAt] = useState(50);
  const resolution = art.labels === "resolution";
  return (
    <div className="ta-cmp" data-labels={art.labels} style={{ ["--at" as string]: `${at}%`, ["--focus" as string]: art.focus }}>
      <Photo src={art.after} />
      <div className="ta-before"><Photo src={art.before} /></div>
      <span className="ta-cmp-tag" data-side="before">
        {resolution ? intl.formatMessage({ id: "start.band.try.art.low", defaultMessage: "640p" }) : intl.formatMessage({ id: "start.band.try.art.before", defaultMessage: "Before" })}
      </span>
      <span className="ta-cmp-tag" data-side="after">
        {resolution ? intl.formatMessage({ id: "start.band.try.art.high", defaultMessage: "1080p" }) : intl.formatMessage({ id: "start.band.try.art.after", defaultMessage: "After" })}
      </span>
      {art.ask && <span className="ta-cmp-ask">{intl.formatMessage(art.ask)}</span>}
      <input type="range" min={0} max={100} value={at} onChange={(e) => setAt(e.currentTarget.valueAsNumber)}
        aria-label={intl.formatMessage({ id: "start.band.try.art.compare", defaultMessage: "Drag to compare" })} />
      <span className="ta-cmp-handle" aria-hidden><i /></span>
    </div>
  );
}

function Week() {
  const intl = useIntl();
  return (
    <div className="ta-week">
      <div><CalendarDays size={18} />{intl.formatMessage({ id: "start.band.try.art.week", defaultMessage: "Next week" })}</div>
      {TRY_PLAN.map(({ day, at, topic }) => (
        <div key={day}>
          <b>{intl.formatDate(new Date(2026, 5, day), { weekday: "short" })}</b>
          <span>{topic}</span>
          <time>{intl.formatTime(new Date(2026, 5, day, at[0], at[1]), { hour: "numeric", minute: "2-digit" })}</time>
        </div>
      ))}
    </div>
  );
}

function Slides({ art }: { art: Extract<Art, { kind: "slides" }> }) {
  const [index, setIndex] = useState(0);
  const slides = art.slides.map(({ url, name, type }, position): PostMedia => ({
    id: url, publicUrl: url, mediaType: "image", mimeType: type, fileName: name,
    position, status: "uploaded", uploadedAt: null, expiresAt: null, fileSize: 0,
  }));
  return (
    <div className="ta-slides">
      <InstagramCarousel slides={slides} index={index} onIndex={setIndex} ratio={1.55} />
      <InstagramDots count={slides.length} index={index} />
      <PlatformBadge platform="instagram" size={25} iconSize={15} />
    </div>
  );
}

export function TryArt({ art, label }: { art: Art; label: string }) {
  const intl = useIntl();
  switch (art.kind) {
    case "image":
      return <><Photo src={art.src} alt={label} /><Original src={art.photo} /></>;
    case "from-photo":
    case "captions":
      return (
        <>
          {art.kind === "from-photo" && <Original src={art.photo} />}
          <HomeLoop media={{ poster: art.poster, webm: `${art.loop}.webm`, mp4: `${art.loop}.mp4` }} ratio="16/10" label={label} />
          {art.kind === "captions" && (
            <div className="ta-caption" dir="ltr">
              {TRY_CAPTIONS.map(({ network, text }) => <p key={network}><PlatformBadge platform={network} size={20} iconSize={12} />{text}</p>)}
            </div>
          )}
        </>
      );
    case "thumb":
      return <Photo src={art.result} alt={label} />;
    case "slides":
      return <Slides art={art} />;
    case "youtube":
      return (
        <>
          <div className="ta-video"><Photo src={art.thumb} alt={TRY_YOUTUBE.title} /><PlatformBadge platform="youtube" size={28} iconSize={18} /></div>
          <div className="ta-excerpt" dir="ltr">
            <div className="ta-byline">
              <Photo src={TRY_AUTHORS.founderX.avatar} />
              {TRY_AUTHORS.founderX.name}<VerifiedBadge type="blue" className="size-4" />
              <PlatformBadge platform="x" size={18} iconSize={11} />
            </div>
            <p>{TRY_YOUTUBE.opening}</p>
          </div>
        </>
      );
    case "notes":
      return (
        <>
          <Photo src="/images/landing/alpine.webp" />
          <div className="ta-copy" dir="ltr">
            <PlatformBadge platform="instagram" size={25} iconSize={15} />
            <strong>{TRY_NOTES.name}</strong>
            <p>{TRY_NOTES.opening}</p>
          </div>
        </>
      );
    case "thread":
      return (
        <>
          <Photo src="/images/landing/forest-runner.jpg" />
          <div className="ta-copy" dir="ltr">
            <PlatformBadge platform="x" size={24} iconSize={14} />
            {TRY_THREAD.map((text) => <p key={text}>{text}</p>)}
          </div>
        </>
      );
    case "article":
      return (
        <div className="ta-article" dir="ltr">
          <div><Link2 size={16} />{TRY_ARTICLE.source}<PlatformBadge platform="linkedin" size={26} iconSize={16} /></div>
          <strong>{TRY_ARTICLE.title}</strong>
          <p>{TRY_ARTICLE.opening}</p>
        </div>
      );
    case "calendar":
      return (
        <>
          <Photo src={TRY_CALENDAR.thumb} />
          <div className="ta-copy" dir="ltr">
            <CalendarDays size={23} />
            <strong>{TRY_CALENDAR.post}</strong>
            <p>{intl.formatMessage({ id: "start.band.try.art.tomorrow", defaultMessage: "Tomorrow" })}</p>
            <time>{intl.formatTime(new Date(2026, 0, 1, 9), { hour: "numeric", minute: "2-digit" })}</time>
          </div>
        </>
      );
    case "compare":
      return <Compare art={art} />;
    case "doc":
      return <Week />;
    case "film": {
      const film = VIDEO_CLIPS.find((item) => item.key === art.clip)!;
      const media = clipFiles(film);
      return (
        <>
          <HomeLoop media={{ poster: media.poster, mp4: media.loop }} ratio="16/9" label={label} />
          {art.clip === "vlog" && <div className="ta-copy" dir="ltr"><b>{TRY_SCRIPT.at}</b><p>{TRY_SCRIPT.text}</p></div>}
        </>
      );
    }
  }
}
