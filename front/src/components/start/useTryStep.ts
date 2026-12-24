"use client";

import { useCallback, useEffect, useRef } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import type { ComposerFill } from "@/components/chat/imageMode/useComposerImageSettings";
import { aiVideoPrice, choiceFor } from "@/components/media/useAiVideoForm";
import { getAiVideoModels, type AiVideoModels } from "@/services/aiVideos";
import { useAccessState } from "@/hooks/useAccessState";
import type { ChatInputActions } from "@/hooks/useChatInputState";

import { bandValues, partRange } from "./band/board";
import { ARRIVAL_ASKS, TRY_STEPS, type TryAsk, type TryRef, type TrySettings } from "./band/trySteps";
import type { BandOrigin } from "./useStartComposer";

/** A step’s own files, attached just like the user’s. */
async function refFiles(refs: readonly TryRef[]): Promise<File[]> {
  return Promise.all(
    refs.map(async (ref) => {
      const res = await fetch(ref.url);
      if (!res.ok) throw new Error(`${ref.url}: ${res.status}`);
      return new File([await res.blob()], ref.name, { type: ref.type });
    }),
  );
}

/** The format pill's names for the post types a step sets (`back/app/services/post_formats.py`). */
const POST_TYPE_NAMES: Record<NonNullable<TrySettings["postType"]>, string> = {
  thread: "Thread",
  listicle: "Listicle",
  one_liner: "One-Liner",
};

type FormatActions = Pick<ChatInputActions, "setSelectedPostType" | "setSelectedLength">;

type PickScene = (
  scene: { id: string },
  prompt: string,
  from?: { band?: BandOrigin; select?: [number, number] | null },
) => boolean;

type Example = NonNullable<ComposerFill["example"]>;
type ImageControls = { fill: (next: ComposerFill) => void; defaultModel: string | null };

/** A tool is a model ID in video_defaults, without any generation settings. */
export function videoExample(preset: NonNullable<TrySettings["video"]>, catalogue: AiVideoModels): Pick<Example, "video" | "videoTool"> | null {
  const { kind, seconds } = preset;
  if (kind === "generate" && preset.cheapest) {
    const wanted = { aspect: "9:16", duration: seconds, resolution: "720p", sound: true };
    const [best] = catalogue.models
      .filter((m) => !m.subscription && m.aspects.includes("9:16") && m.durations.includes(seconds))
      .map((m) => ({ model: m.id, choice: choiceFor(m, wanted), price: aiVideoPrice(m, choiceFor(m, wanted), false) ?? Infinity }))
      .sort((a, b) => a.price - b.price);
    return best ? { video: { model: best.model, choice: best.choice } } : null;
  }
  if (kind === "generate") {
    const fits = (m: AiVideoModels["models"][number]) =>
      m.takes_reference_photos && m.aspects.includes("9:16") && m.durations.includes(seconds);
    const model = catalogue.models.find((m) => m.id === catalogue.default_model && fits(m))
      ?? catalogue.models.find((m) => !m.subscription && fits(m));
    if (!model) return null;
    return { video: { model: model.id, choice: choiceFor(model, { aspect: "9:16", duration: seconds, resolution: "720p", sound: true }) } };
  }
  const tools = kind === "change"
    ? catalogue.changers.filter((t) => t.min_seconds <= seconds && seconds <= t.max_seconds + 0.5)
    : catalogue.upscalers.filter((t) => seconds <= t.max_seconds);
  const tool = kind === "upscale" ? tools.find((t) => t.key === catalogue.default_upscaler) ?? tools[0] : tools[0];
  return tool ? { video: null, videoTool: tool.id } : null;
}

/**
 * Commit a complete example together. A late file must never replace a newer example or the user's draft.
 * In view mode its send, files and model all need a plan: the plans open instead.
 */
export function useTryStep(pickScene: PickScene, images: ImageControls, format: FormatActions) {
  const intl = useIntl();
  const { planFirst } = useAccessState();
  const selection = useRef(0);
  const latest = useRef({ pickScene, images, format });
  useEffect(() => { latest.current = { pickScene, images, format }; }, [pickScene, images, format]);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  return useCallback(
    async (step: TryAsk, prompt: string, select: [number, number] | null) => {
      if (planFirst()) return;
      const request = ++selection.current;
      const { postType, aspect, video } = step.settings ?? {};
      let files: File[] = [];
      let settings: Pick<Example, "video" | "videoTool"> | null = { video: null };
      try {
        if (step.refs || video) {
          [files, settings] = await Promise.all([
            refFiles(step.refs ?? []),
            video ? getAiVideoModels().then((catalogue) => videoExample(video, catalogue)) : settings,
          ]);
        }
      } catch (error) {
        if (!mounted.current || request !== selection.current) return;
        console.error("Could not prepare example:", error);
        toast.error(intl.formatMessage({ id: "start.band.try.attach_failed", defaultMessage: "Couldn’t load the example. Try again." }));
        return;
      }
      if (!mounted.current || request !== selection.current) return;
      if (!settings) {
        toast.error(intl.formatMessage({ id: "start.band.try.unavailable", defaultMessage: "No video model is available for this example. Try another one." }));
        return;
      }
      const current = latest.current;
      const seeded = current.pickScene({ id: `band-try-this-${step.id}` }, prompt, { band: { block: "try-this", entry: step.id }, select });
      if (!seeded) {
        toast.info(intl.formatMessage({
          id: "start.band.try.draft",
          defaultMessage: "Your draft is still in chat. Clear it to try this example.",
        }));
        return;
      }
      current.format.setSelectedPostType(postType ? { slug: postType, name: POST_TYPE_NAMES[postType] } : null);
      current.format.setSelectedLength(null);
      const image = aspect ? { model: current.images.defaultModel, aspect } : null;
      current.images.fill({ exampleFiles: files, example: { ...settings, image } });
    },
    [intl, planFirst],
  );
}

/**
 * `/app?try=<step>` (a step picked in the header's Setup panel on another page, or an `ARRIVAL_ASKS` link): that step into the composer once the
 * page is ready, and the address back to /app.
 */
export function useTryArrival(run: (step: TryAsk, prompt: string, select: [number, number] | null) => void, ready: boolean): void {
  const intl = useIntl();
  const params = useSearchParams();
  const router = useRouter();
  const id = params.get("try");
  const done = useRef<string | null>(null);
  useEffect(() => {
    if (!id) { done.current = null; return; }
    if (!ready || done.current === id) return;
    done.current = id;
    router.replace("/app");
    const step: TryAsk | undefined = [...TRY_STEPS, ...ARRIVAL_ASKS].find((s) => s.id === id);
    if (!step) return;
    const prompt = intl.formatMessage(step.prompt, bandValues(intl, step.prompt));
    run(step, prompt, step.select ? partRange(prompt, intl.formatMessage(step.select)) : null);
  }, [id, ready, run, router, intl]);
}
