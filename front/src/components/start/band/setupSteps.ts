import type { MessageDescriptor } from "react-intl";

import { CONNECT_TAB_HREF } from "@/components/mcp/guide";
import type { components } from "@/types/api.generated";

import { offeredNetworks } from "./offeredNetworks";
import { keyAction, serviceHref, suggestedClient, type SetupClient } from "./setupPaths";
import type { BandLoop } from "./bandMedia";
import type { BandMessage, BlockCta } from "./board";

export type HomeSetup = components["schemas"]["HomeSetupRead"];

export type SetupStepId = "connect" | "post" | "ai" | "voice";

export interface SetupStep {
  id: SetupStepId;
  client?: SetupClient | null;
  keyPending?: boolean;
  done: boolean;
  /** Optional steps (the AI app, the writing style) may be skipped; the others must be done. */
  optional: boolean;
  /** The user skipped it (an optional step not done): it counts as resolved. */
  skipped: boolean;
  /** It cannot start yet: the writing style before any account (it learns from one). */
  blocked: boolean;
  /** The landing loop on top of the step's card. */
  loop: BandLoop;
}

/**
 * Where an optional step's skip is stored, per user: its key in
 * `onboarding_checklist`, written `"skipped"` by `PATCH
 * /api/auth/onboarding/<key>/skip` and removed by `…/unskip`.
 * The AI app is the journey's own `connect_ai`.
 */
export const SKIP_KEYS: Partial<Record<SetupStepId, string>> = { ai: "connect_ai", voice: "writing_style" };

/** The steps this user skipped, from their `onboarding_checklist`. */
export function skippedSteps(checklist: Record<string, unknown> | null | undefined): Set<SetupStepId> {
  const ids = Object.entries(SKIP_KEYS)
    .filter(([, key]) => checklist?.[key] === "skipped")
    .map(([id]) => id as SetupStepId);
  return new Set(ids);
}

/**
 * The "Get Postory ready" steps, in order, each done from the server's own
 * read (`GET /api/home/setup`): an account and a first post (both needed),
 * then an AI app and the writing style (both optional: skipped, they count as
 * resolved; done, a skip no longer matters). View mode shows the same steps; a
 * press on one opens the plans (`StartBand`, `OnboardingPopover`).
 */
export function setupSteps(
  setup: HomeSetup,
  skipped: ReadonlySet<SetupStepId> = new Set(),
): SetupStep[] {
  const step = (id: SetupStepId, done: boolean, optional: boolean, loop: BandLoop, blocked = false): SetupStep => ({
    id,
    done,
    optional,
    skipped: optional && !done && skipped.has(id),
    blocked: !done && blocked,
    loop,
  });
  const client = suggestedClient(setup);
  const ai = { ...step("ai", setup.ai_connected === true, true, client === "claude" ? "claude" : "chatgpt"), client, keyPending: setup.key_pending };
  const connect = step("connect", setup.account_connected === true, false, "bento-calendar");
  const post = step("post", setup.first_post === true, false, "create");
  const voice = step("voice", setup.voice_ready === true, true, "agent", setup.account_connected !== true);
  // Keep the same four step IDs across Home and the Setup menu. A specific signup
  // path leads only until that connection is made or skipped.
  return client && !stepResolved(ai) ? [ai, connect, post, voice] : [connect, post, ai, voice];
}

/** Done, or skipped: the step needs nothing more. */
export function stepResolved(step: SetupStep): boolean {
  return step.done || step.skipped;
}

/** Every step done or skipped: setup is finished. */
export function setupFinished(steps: readonly SetupStep[]): boolean {
  return steps.every(stepResolved);
}

/** The first unfinished step in the order suggested for this account. */
export function nextSetupStep(steps: readonly SetupStep[]): SetupStepId | null {
  return steps.find((s) => !stepResolved(s))?.id ?? null;
}

/**
 * Where setup stands, for every surface that shows it (Home's card and
 * checklist, the header's Setup pill and panel): the completed steps, excluding skips,
 * how many there are, what is left, and the step marked next.
 */
export interface SetupProgress {
  done: number;
  total: number;
  left: number;
  next: SetupStepId | null;
  finished: boolean;
}

export function setupProgress(steps: readonly SetupStep[]): SetupProgress {
  const done = steps.filter((s) => s.done).length;
  const total = steps.filter((s) => !s.skipped).length;
  return {
    done,
    total,
    left: total - done,
    next: nextSetupStep(steps),
    finished: setupFinished(steps),
  };
}

/** Every step done or skipped once: the checklist never comes back (`onboarding_checklist` flag). */
export const SETUP_DONE_FLAG = "start_setup_done";

/**
 * Each step's words: its title, its line (the lead, which has room), its
 * short line (a checklist row: one line that fits the narrowest panel), and
 * what its loop shows.
 */
export const STEP_TEXT: Record<
  SetupStepId,
  { title: MessageDescriptor; line: BandMessage; short: MessageDescriptor; loop: MessageDescriptor }
> = {
  connect: {
    title: { id: "start.band.setup.connect.label", defaultMessage: "Connect a channel" },
    line: {
      id: "start.band.setup.connect.line",
      defaultMessage: "{networks}: Postory publishes there, and its agent reads your past posts for context.",
      // Read when it is shown: the catalog may arrive after this module loads.
      values: { networks: () => offeredNetworks().map((n) => n.label) },
    },
    short: { id: "start.band.setup.connect.short", defaultMessage: "Postory posts there for you." },
    loop: {
      id: "start.band.setup.connect.loop",
      defaultMessage: "The Postory calendar with a week of posts on X, Threads and Bluesky",
    },
  },
  post: {
    title: { id: "start.band.setup.post.label", defaultMessage: "Your first post" },
    line: {
      id: "start.band.setup.post.line",
      defaultMessage: "Say the topic, then schedule what the agent writes.",
    },
    short: { id: "start.band.setup.post.short", defaultMessage: "Say the topic, then schedule what the agent writes." },
    loop: { id: "start.band.setup.post.loop", defaultMessage: "AI Post Studio turning one idea into posts and an image" },
  },
  ai: {
    title: { id: "start.band.setup.ai.label", defaultMessage: "Connect ChatGPT or Claude" },
    line: {
      id: "start.band.setup.ai.line",
      defaultMessage: "Or any AI agent. Ask in the AI you already use: it drafts and schedules in Postory.",
    },
    short: { id: "start.band.setup.ai.short", defaultMessage: "Or any AI agent. Schedule from the AI you use." },
    loop: { id: "start.band.setup.ai.loop", defaultMessage: "ChatGPT writing posts and scheduling them in Postory" },
  },
  voice: {
    title: { id: "start.band.setup.voice.label", defaultMessage: "Your channel profile" },
    line: {
      id: "start.band.setup.voice.line",
      defaultMessage: "It reads your past posts so the agent knows your topics and what worked.",
    },
    short: { id: "start.band.setup.voice.short", defaultMessage: "It reads your past posts." },
    loop: { id: "start.band.setup.voice.loop", defaultMessage: "Postory’s agent creating posts for your channel" },
  },
};

/** The writing-style row's line before any account: it learns from one. */
export const VOICE_BLOCKED_LINE: MessageDescriptor = {
  id: "start.band.setup.voice.blocked_line",
  defaultMessage: "Connect a channel first.",
};

/** The writing-style row's line once the style is ready (one short line, as the rows'). */
export const VOICE_READY_LINE: MessageDescriptor = {
  id: "start.band.setup.voice.ready_line",
  defaultMessage: "Ready. Have the agent create a post.",
};

const CONNECT_CTA: BlockCta = {
  kind: "action",
  action: "connect_account",
  label: { id: "start.band.setup.connect.cta", defaultMessage: "Connect a channel" },
};

/**
 * A step's one button: connect opens the connect flow in place, the first
 * post and a ready voice seed the composer, the voice opens the account its
 * style is read from, the AI app the connect tab. A blocked step has none
 * (the voice before any account); with only an account it cannot read
 * (LinkedIn), the voice asks for one it can.
 */
export function stepCta(step: SetupStep, voiceConnectionId: string | null): BlockCta | null {
  if (step.blocked) return null;
  switch (step.id) {
    case "connect":
      return CONNECT_CTA;
    case "post":
      return {
        kind: "prompt",
        prompt: { id: "start.band.setup.post.prompt", defaultMessage: "Write a post about " },
        label: { id: "start.band.setup.post.cta", defaultMessage: "Write it" },
      };
    case "ai":
      if (step.client === "api" || step.client === "n8n") {
        return { kind: "link", href: serviceHref(step.client, step.keyPending), label: keyAction(step.client, step.keyPending) };
      }
      return {
        kind: "link",
        href: step.client ? serviceHref(step.client) : CONNECT_TAB_HREF,
        label: step.client ? { id: "start.setup.guide", defaultMessage: "Open setup guide" }
          : { id: "start.band.setup.ai.cta", defaultMessage: "Connect an AI agent" },
      };
    case "voice":
      if (step.done) {
        return {
          kind: "prompt",
          prompt: { id: "start.band.setup.voice.prompt", defaultMessage: "Create a post about " },
          label: { id: "start.band.setup.voice.write", defaultMessage: "Create a post" },
        };
      }
      return voiceConnectionId
        ? {
            kind: "link",
            href: `/accounts/${encodeURIComponent(voiceConnectionId)}`,
            label: { id: "start.band.setup.voice.cta", defaultMessage: "Build your profile" },
          }
        : {
            kind: "action",
            action: "connect_account",
            label: { id: "start.band.setup.voice.connect", defaultMessage: "Add X, Threads or Bluesky" },
          };
  }
}
