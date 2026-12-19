"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useIntl, type MessageDescriptor } from "react-intl";


import { useNetworks } from "@/contexts/NetworksContext";
import { isAvailableNetwork } from "@/lib/networkLimits";
import { cn } from "@/lib/utils";
import { getPublicShowcase, type ShowcaseItem } from "@/services/showcase";

import { linkRange, partRange } from "../band/board";
import { AGENT_TASKS, type AgentTask } from "./agentTasks";
import { AgentTaskCard } from "./AgentTaskCard";
import { ExampleCard, exampleShows, exampleTab } from "./ExampleCard";
import { GALLERY_POSTS, OPEN_BEFORE_CATALOG, type GalleryCategory, type GalleryPlatform, type GalleryPost } from "./galleryData";
import { GalleryPostCard } from "./GalleryPostCard";

/** "video": the Showcase account's real videos (the catalog's `app_gallery` examples), shown once there are some. */
type Tab = "all" | "video" | GalleryCategory;
const TABS: Tab[] = ["all", "agent", "text", "media"];
const TABS_WITH_VIDEO: Tab[] = ["all", "video", "agent", "text", "media"];

type Item =
  | { kind: "post"; post: GalleryPost }
  | { kind: "task"; task: AgentTask }
  | { kind: "example"; example: ShowcaseItem };

/**
 * The posts this user sees: those on a network their catalog lists — the one the
 * "Write for" picker reads, so a preview network (TikTok: admins
 * and app reviewers) shows to everyone once it is released, as Instagram and Facebook do.
 * Until the catalog loads, only the networks every user has.
 */
export function visiblePosts(catalogLoaded: boolean): GalleryPost[] {
  return GALLERY_POSTS.filter((p) =>
    catalogLoaded ? isAvailableNetwork(p.platform) : OPEN_BEFORE_CATALOG.has(p.platform),
  );
}

/**
 * "All": the posts in their order with the agent tasks spread through them: the first after
 * the third post (the carousels fill a three-column first row), then every few, wider apart in a longer list.
 */
function allItems(posts: readonly GalleryPost[]): Item[] {
  const out: Item[] = [];
  const step = Math.max(3, Math.floor(posts.length / (AGENT_TASKS.length + 1)));
  let t = 0;
  posts.forEach((post, i) => {
    out.push({ kind: "post", post });
    if (i % step === 2 && t < AGENT_TASKS.length) out.push({ kind: "task", task: AGENT_TASKS[t++] });
  });
  while (t < AGENT_TASKS.length) out.push({ kind: "task", task: AGENT_TASKS[t++] });
  return out;
}

/** The gap between the cards, both ways (px; `gap-4`, `mb-4`). */
const GAP = 16;

/** Columns for the gallery's width: as its container queries (`@xl` 36rem, `@4xl` 56rem, `@6xl` 72rem). */
export function columnsFor(width: number): number {
  return width >= 1152 ? 4 : width >= 896 ? 3 : width >= 576 ? 2 : 1;
}

/**
 * The masonry, row by row: card i in column i mod N, under the card before it there —
 * cards 1..N make the first row (CSS columns would fill the first column top to bottom).
 */
export function placeCards(width: number, heights: readonly number[]) {
  const columns = columnsFor(width);
  const cardWidth = (width - GAP * (columns - 1)) / columns;
  const bottoms = new Array<number>(columns).fill(0);
  const places = heights.map((h, i) => {
    const column = i % columns;
    const place = { column, left: column * (cardWidth + GAP), top: bottoms[column] };
    bottoms[column] += h + GAP;
    return place;
  });
  return { columns, cardWidth, places, height: Math.max(0, Math.max(...bottoms) - GAP) };
}

/**
 * Lays the list's cards out by `placeCards`, before the first paint and again as the
 * gallery or a card resizes. The DOM keeps the list's order, so tab order follows the rows;
 * without it (no script yet) the list falls back to CSS columns.
 */
function useRowMasonry(items: readonly Item[]) {
  const list = useRef<HTMLUListElement>(null);
  useLayoutEffect(() => {
    const ul = list.current;
    if (!ul) return;
    // New items (the catalog's examples land in front of the drawn ones, or a tab): the row starts at its first card.
    let fresh = true;
    const layout = () => {
      const cards = Array.from(ul.children) as HTMLElement[];
      const width = ul.clientWidth;
      // One column (a phone): the cards are a swipe row (start.css), laid out by CSS alone — a column of
      // full-width examples ran the page ~18,000px long.
      if (columnsFor(width) === 1) {
        for (const card of cards) {
          card.style.position = card.style.width = card.style.left = card.style.top = "";
        }
        ul.style.height = "";
        ul.dataset.masonry = "row";
        // Chrome kept the old first card in view as the examples landed before it (the row opened on its 10th card).
        if (fresh) ul.scrollLeft = 0;
        fresh = false;
        return;
      }
      const { cardWidth } = placeCards(width, []);
      for (const card of cards) {
        card.style.position = "absolute";
        card.style.width = `${cardWidth}px`;
      }
      const { places, height } = placeCards(width, cards.map((c) => c.offsetHeight));
      cards.forEach((card, i) => {
        card.style.left = `${places[i].left}px`;
        card.style.top = `${places[i].top}px`;
      });
      ul.style.height = `${height}px`;
      ul.dataset.masonry = "on";
    };
    layout();
    // A resize lays out on the next frame: never inside the observer's own pass.
    let frame = 0;
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(layout);
    });
    observer.observe(ul);
    for (const card of Array.from(ul.children)) observer.observe(card);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [items]);
  return list;
}

/** The real examples first — in "All" and in their own tab — then the gallery's drawn ones. */
function itemsFor(tab: Tab, posts: readonly GalleryPost[], examples: readonly ShowcaseItem[]): Item[] {
  const real: Item[] = examples
    .filter((example) => tab === "all" || exampleTab(example) === tab)
    .map((example) => ({ kind: "example", example }));
  if (tab === "all") return [...real, ...allItems(posts)];
  if (tab === "video") return real;
  if (tab === "agent") return [...real, ...AGENT_TASKS.map((task) => ({ kind: "task" as const, task }))];
  return [...real, ...posts.filter((p) => p.category === tab).map((post) => ({ kind: "post" as const, post }))];
}

/**
 * "Use this prompt": the example's id and prompt; `withPhoto` when it means the
 * user's own photo or video (the picker opens too); `select`, the part to select as it lands
 * (its link: the user puts their own); `network`, the network a post's prompt names
 * (the composer names the picked account's network in its place).
 */
export interface UsePromptHow {
  withPhoto?: boolean;
  select?: [number, number];
  network?: GalleryPlatform;
}
type UsePrompt = (id: string, prompt: string, how: UsePromptHow) => void;

interface GalleryProps {
  /** Hands an example's prompt to the composer; absent (read-only), the prompt only shows. */
  onUsePrompt?: UsePrompt;
  /** A real example's "Use this prompt": its words, photos and settings into this page's composer. */
  onUseExample?: (id: string) => void;
}

/**
 * The catalog's real examples for the app's gallery — every kind a curator ticked "App dashboard" on from the
 * Showcase account (a post's or a file's "Feature on site"), each with the prompt that made it.
 */
function useShowcaseExamples(): ShowcaseItem[] {
  const [examples, setExamples] = useState<ShowcaseItem[]>([]);
  useEffect(() => {
    let live = true;
    getPublicShowcase("app_gallery")
      .then((items) => {
        if (live) setExamples(items.filter(exampleShows));
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);
  return examples;
}

/**
 * "Made with Postory": tabs by the kind of task — real videos (once the catalog has some), agent
 * tasks, text posts, media posts — over a masonry of examples drawn as each network shows them, the
 * Showcase account's real ones first.
 * The prompt behind an example shows under the mouse, in keyboard focus or on a tap, with "Use this
 * prompt"; a real example's opens it as the user's own new chat (`/app?example=`: its photos copied in,
 * its words and video settings in the composer, nothing sent).
 */
export function Gallery({ onUsePrompt, onUseExample }: GalleryProps) {
  const intl = useIntl();
  const [tab, setTab] = useState<Tab>("all");
  const catalog = useNetworks();
  const examples = useShowcaseExamples();
  const tabs = examples.some((e) => exampleTab(e) === "video") ? TABS_WITH_VIDEO : TABS;
  const items = useMemo(() => itemsFor(tab, visiblePosts(catalog !== null), examples), [tab, catalog, examples]);
  const list = useRowMasonry(items);

  const tabLabel = (t: Tab) =>
    t === "all"
      ? intl.formatMessage({ id: "start.gallery.tab.all", defaultMessage: "All" })
      : t === "video"
        ? intl.formatMessage({ id: "start.gallery.tab.video", defaultMessage: "Videos" })
      : t === "agent"
        ? intl.formatMessage({ id: "start.gallery.tab.agent", defaultMessage: "Agent" })
        : t === "text"
          ? intl.formatMessage({ id: "start.gallery.tab.text", defaultMessage: "Text posts" })
          : intl.formatMessage({ id: "start.gallery.tab.media", defaultMessage: "Media posts" });

  return (
    <section aria-labelledby="start-gallery-title" className="@container/gallery" data-testid="start-gallery">
      {/* md:pr-16: the page's floating "+" (AddFab, fixed bottom-right) would
          cover the last tab when this row rests at the window's foot; the row ends left of it.
          Not on a phone: there the tabs take the full width and the padding would scroll them. */}
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 md:pr-16">
        <div>
          <h2 id="start-gallery-title" className="text-[22px] font-semibold tracking-[-0.02em] text-ink md:text-[26px]">
            {intl.formatMessage({ id: "start.gallery.title", defaultMessage: "Made with Postory" })}
          </h2>
          <p className="mt-1 text-[13.5px] text-dim">
            {intl.formatMessage({
              id: "start.gallery.subtitle",
              defaultMessage: "Example posts and the prompts behind them",
            })}
          </p>
        </div>
        <div
          role="group"
          aria-label={intl.formatMessage({ id: "start.gallery.filter_label", defaultMessage: "Kinds of examples" })}
          className="flex max-w-full gap-1 overflow-x-auto rounded-full bg-panel p-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        >
          {tabs.map((t) => (
            <button
              key={t}
              type="button"
              aria-pressed={tab === t}
              onClick={() => setTab(t)}
              className={cn(
                "shrink-0 rounded-full px-3.5 py-1.5 text-[13px] font-medium transition-colors focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
                tab === t ? "bg-card text-ink shadow-sm" : "text-dim hover:text-ink",
              )}
            >
              {tabLabel(t)}
            </button>
          ))}
        </div>
      </div>

      <ul
        ref={list}
        className="start-gallery-list relative mt-5 columns-1 gap-4 @xl/gallery:columns-2 @4xl/gallery:columns-3 @6xl/gallery:columns-4 data-[masonry=on]:columns-auto"
      >
        {items.map((item) =>
          item.kind === "example" ? (
            <RevealCard
              key={item.example.id}
              id={item.example.id}
              prompt={item.example.prompt}
              onUsePrompt={onUsePrompt}
              onUse={onUseExample ? () => onUseExample(item.example.id) : undefined}
              agent={item.example.kind === "automation"}
            >
              <ExampleCard item={item.example} />
            </RevealCard>
          ) : item.kind === "post" ? (
            <RevealCard
              key={item.post.id}
              id={item.post.id}
              prompt={item.post.prompt}
              withPhoto={item.post.source === "photo" || item.post.source === "clip"}
              select={item.post.select}
              network={item.post.platform}
              onUsePrompt={onUsePrompt}
            >
              <GalleryPostCard post={item.post} />
            </RevealCard>
          ) : (
            <RevealCard
              key={item.task.id}
              id={item.task.id}
              prompt={item.task.prompt}
              select={item.task.select}
              onUsePrompt={onUsePrompt}
              agent
            >
              <AgentTaskCard task={item.task} />
            </RevealCard>
          ),
        )}
      </ul>
    </section>
  );
}

interface RevealCardProps {
  id: string;
  /** Its words: a gallery entry's message, or a catalog example's own prompt. */
  prompt: MessageDescriptor | string;
  /** In place of handing the prompt to the composer (a real example brings its photos and settings too). */
  onUse?: () => void;
  agent?: boolean;
  withPhoto?: boolean;
  select?: "link" | MessageDescriptor;
  network?: GalleryPlatform;
  onUsePrompt?: UsePrompt;
  children: ReactNode;
}

/**
 * One example in the masonry. Its prompt shows on a glass panel over the
 * card's foot under the mouse or keyboard focus; on a touch screen a tap
 * toggles it. A mouse click anywhere on the card does what its "Use this
 * prompt" does; a touch takes the button once the prompt shows.
 */
function RevealCard({ id, prompt, onUse, agent = false, withPhoto = false, select, network, onUsePrompt, children }: RevealCardProps) {
  const intl = useIntl();
  const [open, setOpen] = useState(false);
  // The pointer that pressed last: a click is the card's "Use this prompt" for the mouse only.
  const pointer = useRef<string>("mouse");
  const text = typeof prompt === "string" ? prompt : intl.formatMessage(prompt);
  // As the band's prompts do (`BlockButton`): the link or the words to replace, selected as the prompt lands.
  const range = select === undefined ? null : select === "link" ? linkRange(text) : partRange(text, intl.formatMessage(select));
  // Read-only (no onUsePrompt): nothing is handed over, a catalog example opens no chat either.
  const use = onUsePrompt
    ? onUse ?? (() =>
        onUsePrompt(id, text, {
          ...(withPhoto ? { withPhoto: true } : range ? { select: range } : {}),
          ...(network ? { network } : {}),
        }))
    : undefined;
  return (
    <li
      data-testid="start-gallery-item"
      data-id={id}
      data-open={open ? "true" : "false"}
      onPointerDown={(e) => {
        pointer.current = e.pointerType || "mouse";
      }}
      onClick={(e) => {
        const target = e.target as Element;
        // The button (and anything else of its own) answers for itself: never twice.
        if (target.closest("button, a")) return;
        if (pointer.current === "mouse") {
          use?.();
          return;
        }
        // A tap on a touch screen toggles the prompt wherever it lands — on a carousel's or
        // strip's slides too, raised over the tap layer to take a swipe (a swipe makes no
        // click; a drag's click the carousel swallows). Taps there did nothing.
        // The open prompt's own words keep it open.
        if (target.closest("[data-testid=start-gallery-prompt]")) return;
        setOpen((v) => !v);
      }}
      className={cn(
        use && "cursor-pointer",
        "group/card relative mb-4 break-inside-avoid overflow-hidden rounded-[22px] border border-line2/80 bg-card shadow-[0_1px_2px_rgba(20,20,19,0.04),0_14px_32px_-22px_rgba(20,20,19,0.35)] transition-[box-shadow,transform] duration-300 hover:-translate-y-0.5 hover:shadow-[0_2px_4px_rgba(20,20,19,0.05),0_22px_44px_-24px_rgba(20,20,19,0.45)] motion-reduce:transition-none motion-reduce:hover:translate-y-0 dark:shadow-[0_14px_32px_-22px_rgba(0,0,0,0.8)]",
      )}
    >
      {children}
      {/* Over the card's own controls: a tap or click on it is the card's (its click above). */}
      <div aria-hidden data-testid="start-gallery-tap" className="absolute inset-0" />
      {onUsePrompt && (
      // Only "Recreate", at the card's foot, sliding down into place on hover, focus or a tap — never the prompt
      // written over the post ("…").
      // Above a carousel's slides (raised over the tap layer).
      <div
        data-testid="start-gallery-prompt"
        className={cn(
          "pointer-events-none absolute inset-x-0 bottom-3 z-[2] flex -translate-y-2 justify-center opacity-0 transition-[opacity,transform] duration-200",
          "group-hover/card:pointer-events-auto group-hover/card:translate-y-0 group-hover/card:opacity-100",
          "group-focus-within/card:pointer-events-auto group-focus-within/card:translate-y-0 group-focus-within/card:opacity-100",
          "group-data-[open=true]/card:pointer-events-auto group-data-[open=true]/card:translate-y-0 group-data-[open=true]/card:opacity-100",
          "motion-reduce:translate-y-0 motion-reduce:transition-none",
        )}
      >
        <button
          type="button"
          onClick={use}
          // eslint-disable-next-line no-restricted-syntax -- its tests read each example's prompt from title; to a Hint with them
          title={text}
          className="inline-flex h-9 items-center gap-1.5 rounded-full bg-spot px-4 text-[13px] font-semibold text-spot-ink shadow-[0_8px_24px_-8px_rgba(20,20,19,0.55)] transition-[filter] hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-spot-text"
        >
          {intl.formatMessage({ id: "start.gallery.use", defaultMessage: "Recreate" })}
        </button>
      </div>
      )}
    </li>
  );
}
