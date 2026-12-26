"use client";

import { useCallback, useRef, useState } from "react";
import { useIntl } from "react-intl";

import { ChatSessionStatus } from "@/components/chat/session/ChatSessionView";
import { AddFab, FAB_GAP_PX, FAB_SIZE_PX, fabOverlapsBar } from "@/components/calendar/AddFab";
import { useCreatePostModal } from "@/components/post/useCreatePostModal";
import { useAccessState } from "@/hooks/useAccessState";
import { useAuth } from "@/hooks/useAuth";
import { cn } from "@/lib/utils";

import { AiSourceCard } from "./AiSourceCard";
import type { BandMedia } from "./band/bandMedia";
import { StartBand } from "./band/StartBand";
import { Gallery } from "./gallery/Gallery";
import { StartComposer } from "./StartComposer";
import { StartNotices, useStartNotices } from "./StartNotices";
import { StartTopBar } from "./StartTopBar";
import { useFloatingComposer } from "./useFloatingComposer";
import { useStartComposer } from "./useStartComposer";
import { useExampleArrival, useShowcaseExample } from "./useExample";
import { useTryArrival, useTryStep } from "./useTryStep";
import "./start.css";

/** The gap between the page's last card and the floating composer at full scroll. */
const BOTTOM_GAP_PX = 24;
/** A phone, upright or on its side: there the "+" is hidden (FAB_CLASS). */
const isPhone = () =>
  typeof window !== "undefined" && window.matchMedia("(max-width: 639.98px), (pointer: coarse) and (max-height: 500px)").matches;
const FAB_CLASS = "max-sm:hidden pointer-coarse:[@media(max-height:500px)]:hidden";

/**
 * `/app` — the agent's start page, organised like an AI tool's home: a hero
 * with the question and ONE composer big at the top (what needs attention is
 * the top bar's notices chip); under it the band — strips (an AI app's approval waiting, the first
 * pack's bonus) and the board `band/board.ts` picks for this user (a lead
 * tile, a list panel, small tiles); then "Made with Postory", example posts and
 * agent tasks with the prompts behind them. Once the hero's composer scrolls away the same
 * composer floats at the bottom centre. A send starts an agent chat and opens
 * it at `/studio/<id>` inside the same chat panel (mounted by
 * `ProtectedLayoutClient`, so it does not remount). Every chip, banner, setup
 * step and example seeds the composer through `pickScene` (never over the
 * user's own text). `media`: the landing loops' versioned URLs,
 * read on the server by the route.
 */
export function StartPage({ media }: { media: BandMedia }) {
  const intl = useIntl();
  const { user } = useAuth();
  const { isReadOnly } = useAccessState();
  const { composerRef, ...composer } = useStartComposer();
  // A real example's "Use this prompt" (and the site's `?example=`): into this composer, never another page.
  const openExample = useShowcaseExample(composer.imageSettings.fill);
  const tryStep = useTryStep(composer.pickScene, composer.imageSettings, composer.chatInputState.actions);
  useExampleArrival(openExample, !!user);
  useTryArrival(tryStep, !!user);
  const { openCreatePost, createPostModal, isPreparingPost } = useCreatePostModal();
  const pageRef = useRef<HTMLDivElement>(null);
  const slotRef = useRef<HTMLDivElement>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const float = useFloatingComposer(slotRef, hostRef, pageRef);
  // "Made with Postory" mounts once the band knows its board: nothing under the band shifts (CLS).
  const [bandReady, setBandReady] = useState(false);
  const onBandReady = useCallback(() => setBandReady(true), []);
  // The notices stand above the composer: the composer and the band show once
  // they are known, so nothing moves when they land (CLS; useStartNotices).
  const notices = useStartNotices(composer.chatInputState.state.selectedModel?.slug);
  const held = !notices.ready && "opacity-0";

  if (!user) return null;

  // The manual composer needs an account to post to (a draft in view mode needs none), and a verified email.
  const canCreatePost = user.is_email_verified && (user.has_connectors || isReadOnly);
  // The "+" stands over the composer when the composer reaches into its column (never on a phone: hidden there).
  const fabLifted = float.topFromBottom !== null && fabOverlapsBar(float.rightFromRight);
  const fabShown = canCreatePost && !composer.isCreating;
  const bottomRoom =
    float.topFromBottom === null
      ? undefined
      : float.topFromBottom + (fabShown && fabLifted && !isPhone() ? FAB_GAP_PX + FAB_SIZE_PX : 0) + BOTTOM_GAP_PX;

  return (
    <div ref={pageRef} data-testid="start-page" className="flex min-h-0 min-w-0 flex-1 flex-col bg-background">
      <StartTopBar />
      {/* While a start is in flight the page gives way to the chat page's own
          loader, under the same line that page keeps until the chat shows: one
          loader from the click to the chat. Hidden, not unmounted, so a failed
          start brings the composer back as it was. */}
      {composer.isCreating && (
        <div className="flex min-h-0 flex-1 flex-col">
          <ChatSessionStatus
            isLoading
            error={null}
            notFound={false}
            loadingLabel={intl.formatMessage({
              id: "studio.start.starting_chat",
              defaultMessage: "Starting a new chat…",
            })}
          />
        </div>
      )}
      <div
        data-testid="start-scroll-area"
        className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden"
        hidden={composer.isCreating}
      >
        {/* At the page's foot the last example ends above the floating composer (and the "+"
            when it stands over the composer): the room follows the composer's height as it grows. */}
        <div className="flex w-full flex-col pb-28" style={bottomRoom === undefined ? undefined : { paddingBottom: bottomRoom }}>
          {/* No stacking context here or above: the floating composer's z-index must reach the page. */}
          <section className="relative px-4 pb-8 pt-10 md:px-8 md:pt-14">
            <div aria-hidden className="start-hero-strokes pointer-events-none absolute inset-0" />
            <div className="relative mx-auto flex w-full max-w-4xl flex-col items-center gap-4">
              <h2 className="text-balance text-center text-[24px] font-normal leading-[1.05] tracking-[-0.035em] text-ink md:text-[35px]">
                {intl.formatMessage({ id: "start.title", defaultMessage: "What shall we post today?" })}
              </h2>
              <div ref={slotRef} className="w-full" style={float.slotStyle} data-testid="start-composer-slot">
                <div
                  ref={hostRef}
                  data-floating={float.floating ? "true" : "false"}
                  style={float.hostStyle}
                  className={cn(
                    "start-composer-box flex w-full flex-col gap-2",
                    held,
                    float.floating
                      // No filter here (a drop-shadow made this the backdrop root: the glass box blurred nothing behind it); its lift is start.css's box-shadow.
                      ? "start-float-in fixed bottom-4 z-30 rounded-[22px]"
                      : undefined,
                  )}
                >
                  {!float.floating && <StartNotices state={notices} draft={composer.chatInputState.state.message} />}
                  <StartComposer composer={composer} boxRef={composerRef} compact={float.floating} />
                </div>
              </div>
            </div>
          </section>

          {/* It scrolls under the collapsed Chats toggle: its left edge stays clear of it (SidePanel's --side-panel-inset). */}
          <div className={cn("flex flex-col gap-12 px-4 md:pl-[var(--side-panel-inset,2rem)] md:pr-8", held)}>
            {/* A server of one's own with no AI yet: how to get one, before anything else. */}
            <AiSourceCard />
            {/* Under the hero: this user's next win — setup while it is open, then what's new. */}
            <StartBand
              media={media}
              onTry={(seed) =>
                composer.pickScene({ id: `band-${seed.block}-${seed.entry}` }, seed.prompt, {
                  band: { block: seed.block, entry: seed.entry },
                  select: seed.select,
                })
              }
              onTryStep={tryStep}
              onReady={onBandReady}
            />
            {bandReady && (
              <Gallery
                onUseExample={(id) => void openExample(id)}
                onUsePrompt={(id, prompt, { withPhoto, select, network }) =>
                  withPhoto
                    ? composer.pickWithPhoto({ id: `gallery-${id}` }, prompt, network)
                    : composer.pickScene({ id: `gallery-${id}` }, prompt, { select: select ?? null, network })
                }
              />
            )}
          </div>
        </div>
      </div>
      {/* New post: the calendar's floating button, bottom-right, while the
          user can post; it keeps its place, and stands 12px above the floating composer only
          when that reaches into its column (a narrow window). */}
      {/* Not on a phone: there it covered the setup list's Done / Next; the composer
          above is the way in. */}
      {canCreatePost && !composer.isCreating && (
        <div className={FAB_CLASS}>
        <AddFab
          testId="start-new-post"
          // `openCreatePost` toasts and rethrows for awaiting callers; this one
          // doesn't await, so swallow — else every handled failure is also an
          // unhandled rejection in Analytics.
          onNewPost={() => void openCreatePost().catch(() => {})}
          disabled={isPreparingPost}
          bottomPx={fabLifted && float.topFromBottom !== null ? float.topFromBottom + FAB_GAP_PX : undefined}
        />
        </div>
      )}
      {createPostModal}
    </div>
  );
}
