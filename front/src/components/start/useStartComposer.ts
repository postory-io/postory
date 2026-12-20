"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import analytics from "@/lib/analytics";

import { SESSION_BASE } from "@/components/studio/agentRoutes";
import { useStudioRail } from "@/components/studio/StudioRailContext";
import { askOver, usePostHandoff } from "@/components/chat/attachments/usePostHandoff";
import { useAuth } from "@/hooks/useAuth";
import { clearUnsent, readUnsent, unsentKey } from "@/lib/unsentDraft";
import { setOnboardingFlag } from "@/services/onboarding";
import { isTryStep, triedFlag } from "./band/trySteps";

import { focusSeededField } from "./focusSeededField";
import { clearHomePrefill } from "./homePrefill";
import { useStartArrival } from "./useStartArrival";
import { useStartCapture } from "./capture/useStartCapture";
import { takeStartPhotos } from "./startPhotos";
import { useAttentionFillListener, type AttentionFill } from "./attention/useAttentionChat";
import type { GalleryPlatform } from "./gallery/galleryData";
import { retargetPrompt, type PromptOrigin } from "./gallery/retargetPrompt";
import { useStartChat, type StartedChat } from "./useStartChat";

export { ACCOUNTS_WAIT_MS } from "./useStartChat";

/** The start band's block and entry a seeded prompt came from. */
export interface BandOrigin {
  block: string;
  entry: string;
}

export interface PickedScene {
  id: string;
}

/**
 * The start page's one composer: what a send does, and what may fill it.
 *
 * A send starts an `agent` chat (`useStartChat`) — no mode to choose: the agent decides
 * whether to write, schedule or answer — then opens it at `/studio/<id>`
 * with the first message handed over in `pending_message_<id>`.
 */
const HOME_TOOL_CONNECTORS = { available: true } as const;

export function useStartComposer() {
  const router = useRouter();
  const { user, refreshUser } = useAuth();
  const { refreshProjects } = useStudioRail();

  /** The scene's prompt last put in the composer: a later pick may replace it, never the user's own text. */
  const [seed, setSeed] = useState<string | null>(null);
  /** The page's own words in the composer (a scene, a link's prompt, a capture's instruction…): not kept until edited. */
  const [pageWords, setPageWords] = useState<string | null>(null);
  const homeKey = unsentKey(user?.id, "home");

  // A showcase scene picked this visit: the first send carries it as `starter_used`.
  const starterUsedRef = useRef(false);
  // The start band's button behind the composer's prompt: its send is `start_band_prompt_sent`.
  const bandSeedRef = useRef<(BandOrigin & { prompt: string }) | null>(null);
  const composerRef = useRef<HTMLDivElement>(null);
  // Set below, once the arrival and the capture are known; read when a send starts.
  const entryFromRef = useRef<{ current: string | null } | null>(null);
  const captureRef = useRef<ReturnType<typeof useStartCapture> | null>(null);

  const onStarted = ({ id, text }: StartedChat) => {
    const band = bandSeedRef.current;
    if (band) {
      analytics.capture("start_band_prompt_sent", {
        block: band.block,
        entry_id: band.entry,
        edited: text.trim() !== band.prompt.trim(),
      });
      // A "Try Postory" step's ask went out: the step is done (struck through in Setup, gone from the band).
      if (band.block === "try-this" && isTryStep(band.entry)) {
        setOnboardingFlag(triedFlag(band.entry))
          .then(() => refreshUser())
          .catch((error: unknown) => console.error("Failed to mark a Try Postory step done:", error));
      }
      bandSeedRef.current = null;
    }
    // A free tool's text, if it was waiting, has gone out with this send (or been replaced).
    clearHomePrefill();
    captureRef.current?.clear();
    if (homeKey) clearUnsent(homeKey);
    refreshUser().catch(() => {});
    refreshProjects();
    router.push(`${SESSION_BASE}/${id}`);
  };

  const chat = useStartChat({
    imageSource: "composer_start",
    takesPosts: true,
    sharedSource: () => {
      const source = captureRef.current?.capture;
      return source ? { kind: source.kind, url: source.url, title: source.title, text: source.text } : undefined;
    },
    analytics: () => ({ entry_from: entryFromRef.current?.current ?? null, starter_used: starterUsedRef.current }),
    onStarted,
  });
  const { chatInputState, attachments, setError } = chat;
  const { setMessage } = chatInputState.actions;

  // Fill the composer, then focus its field with the caret at the end, where the
  // user adds their own detail — once the field is there, and again if it is
  // swapped for another, until the user acts (focusSeededField). Not stopped on
  // unmount: StrictMode's rehearsal unmount would end the one watch a seed gets;
  // a gone page has no field to find, and the watch ends on its own.
  const focusWatchRef = useRef<(() => void) | null>(null);
  const seedComposer = useCallback(
    (text: string, select: [number, number] | null = null, kept = false) => {
      setPageWords(kept ? null : text);
      setMessage(text);
      focusWatchRef.current?.();
      focusWatchRef.current = focusSeededField(() => composerRef.current?.querySelector("textarea"), select);
    },
    [setMessage],
  );

  // Where this visit came from and an arrival prompt (`?from=` / `?prompt=`).
  const entryFrom = useStartArrival({ hasUser: !!user, onPrompt: (prompt, typed) => seedComposer(prompt, null, typed) });
  // A page or selection shared from Chrome: the source waits above the composer, its instruction in it (never sent).
  const captureInstructionRef = useRef<string | null>(null);
  const seedCapture = useCallback(
    (instruction: string) => {
      captureInstructionRef.current = instruction;
      seedComposer(instruction);
    },
    [seedComposer],
  );
  const capture = useStartCapture({ hasUser: !!user, onCapture: seedCapture });
  useEffect(() => {
    entryFromRef.current = entryFrom;
    captureRef.current = capture;
  });

  // Library files the Media page sent here ("Create post in AI Studio"): in the
  // composer's strip as From library picks, once, ready to send.
  const { addFromLibrary } = attachments;
  const hasUser = !!user;
  useEffect(() => {
    if (!hasUser) return;
    const picks = takeStartPhotos();
    if (picks.length) addFromLibrary(picks);
  }, [hasUser, addFromLibrary]);

  // An attention row's Reply: its request in the composer with its channel picked (never sent).
  const { setSelectedConnectionId } = chatInputState.actions;
  const applyAttentionFill = useCallback((fill: AttentionFill) => {
    setSelectedConnectionId(fill.connectionId);
    seedComposer(fill.message);
  }, [setSelectedConnectionId, seedComposer]);
  useAttentionFillListener(applyAttentionFill);

  const message = chatInputState.state.message;

  // A saved post's Open in chat: the post in the strip and its ask, if any, in the field — the user's words, so kept.
  usePostHandoff(hasUser ? "home" : null, attachments.posts, (ask) => {
    const typed = message || (homeKey && readUnsent(homeKey)) || "";
    seedComposer(askOver(ask, typed), null, true);
  });
  // The network of the account "Write for" has picked: a gallery prompt names it.
  const pickedNetwork = chat.connectors?.find((c) => c.id === chatInputState.state.selectedConnectionId)?.platform ?? null;
  // The gallery example behind the seed, while it is one: its prompt follows the picked network.
  const seedOriginRef = useRef<PromptOrigin | null>(null);
  /** A scene's prompt goes in only over an empty composer or the previous scene's prompt. */
  const pickScene = (
    scene: PickedScene,
    prompt: string,
    from?: { band?: BandOrigin; select?: [number, number] | null; network?: GalleryPlatform },
  ): boolean => {
    if (message.trim() !== "" && message !== seed) return false;
    starterUsedRef.current = true;
    bandSeedRef.current = from?.band ? { ...from.band, prompt } : null;
    const origin = from?.network ? { prompt, select: from.select ?? null, network: from.network } : null;
    seedOriginRef.current = origin;
    const fit = origin ? retargetPrompt(origin, pickedNetwork) : { text: prompt, select: from?.select ?? null };
    setSeed(fit.text);
    setError(null);
    seedComposer(fit.text, fit.select);
    analytics.capture("studio_starter_used", { scene: scene.id, mode: "agent" });
    return true;
  };

  // An account picked after the example went in: the untouched prompt names its network
  // (an Instagram account and a Threads example wrote for Threads).
  useEffect(() => {
    const origin = seedOriginRef.current;
    if (!origin || seed === null || message !== seed) return;
    const { text } = retargetPrompt(origin, pickedNetwork);
    if (text === seed) return;
    setSeed(text);
    setPageWords(text);
    setMessage(text);
  }, [pickedNetwork, message, seed, setMessage]);

  /**
   * A prompt about the user's own photo: seeded like a scene, and the composer's
   * attach tile offers its sources — From device, From library (nothing is sent).
   */
  const pickWithPhoto = (scene: PickedScene, prompt: string, network?: GalleryPlatform) => {
    pickScene(scene, prompt, { network });
    attachments.requestSource();
  };

  /** "Remove source": the instruction it seeded goes with it, unless the user has edited it. */
  const removeCapture = () => {
    if (message.trim() === captureInstructionRef.current) setMessage("");
    captureInstructionRef.current = null;
    capture.clear();
  };

  return {
    chatInputState,
    attachments,
    connectors: chat.connectors,
    composerRef,
    isCreating: chat.isCreating,
    /** Why Send waits (0 credits), or null. */
    sendBlockedReason: chat.sendBlockedReason,
    /** The unsent message kept across a reload; a send keeps it until the chat exists. */
    unsent: { key: homeKey, seed: pageWords, sending: chat.isCreating },
    error: chat.error,
    submit: chat.submit,
    pickScene,
    pickWithPhoto,
    /** The image settings the first message carries. */
    imageSettings: chat.imageSettings,
    /** A source shared from Chrome, waiting for Send, and why one was not taken. */
    capture,
    removeCapture,
    /** The composer's connectors: the Home chat runs agent v2, which takes them. */
    toolConnectors: HOME_TOOL_CONNECTORS,
  };
}

export type StartComposerController = ReturnType<typeof useStartComposer>;
