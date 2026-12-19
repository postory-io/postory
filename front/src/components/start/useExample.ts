"use client";

import { useCallback, useEffect, useRef } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useIntl } from "react-intl";
import { toast } from "sonner";

import type { ComposerFill } from "@/components/chat/imageMode/useComposerImageSettings";
import { choiceFor } from "@/components/media/useAiVideoForm";
import { apiErrorMessage } from "@/lib/apiErrorText";
import { getAiVideoModels } from "@/services/aiVideos";
import { confirmedToChatPhoto } from "@/services/chatAttachments";
import { openShowcaseExample, type ShowcaseUseAnswer } from "@/services/showcase";

type AiVideoModels = Awaited<ReturnType<typeof getAiVideoModels>>;

/**
 * The example as the composer takes it: its words, its copied photos and how it was made — a video example's
 * Video pill (the model when this account has it, else the default one with the same shape, length and sound),
 * an image example's model, shape and resolution — held for this chat only, never remembered.
 */
export function exampleFill(example: ShowcaseUseAnswer, catalogue: AiVideoModels | null): ComposerFill {
  const s = example.settings;
  const model =
    example.mode === "video" && catalogue
      ? catalogue.models.find((m) => m.id === s.model) ?? catalogue.models.find((m) => m.id === catalogue.default_model)
      : null;
  const wanted = {
    ...(s.aspect ? { aspect: s.aspect } : {}),
    ...(s.duration ? { duration: s.duration } : {}),
    ...(s.resolution ? { resolution: s.resolution } : {}),
    ...(s.sound != null ? { sound: s.sound } : {}),
  };
  return {
    text: example.prompt,
    photos: example.photos.map((p) => ({ kind: "chat_photo" as const, photo: confirmedToChatPhoto(p) })),
    example: {
      video: model ? { model: model.id, choice: choiceFor(model, wanted) } : null,
      image: example.mode === "image" ? { model: s.model ?? null, aspect: s.aspect ?? null, resolution: s.resolution ?? null } : null,
    },
  };
}

/**
 * "Use this prompt" on a real example (the gallery's, or the site's `/app?example=<id>` after sign-in): the
 * example goes into the composer of the page the user is on — its words, its photos copied in by the server
 * as the user's unsent photos, its settings — never another page, never sent ("…").
 * The user's send starts the chat as any send.
 */
export function useShowcaseExample(fill: (fill: ComposerFill) => void): (id: string) => Promise<void> {
  const intl = useIntl();
  const busy = useRef<string | null>(null);
  return useCallback(
    async (id: string) => {
      if (busy.current === id) return;
      busy.current = id;
      try {
        const answer = await openShowcaseExample(id);
        const catalogue = answer.mode === "video" ? await getAiVideoModels().catch(() => null) : null;
        fill(exampleFill(answer, catalogue));
      } catch (err: unknown) {
        toast.error(apiErrorMessage(err, intl.formatMessage({ id: "showcase.use.failed", defaultMessage: "Couldn't open this example. Try again." }), intl));
      } finally {
        busy.current = null;
      }
    },
    [fill, intl],
  );
}

/** `/app?example=<id>`: the site's "Try this prompt" landing here (through `?next=` after sign-in) — the example
 * in the composer once, and the address back to `/app`. */
export function useExampleArrival(use: (id: string) => Promise<void>, ready: boolean): void {
  const params = useSearchParams();
  const router = useRouter();
  const exampleId = params.get("example");
  const done = useRef<string | null>(null);
  useEffect(() => {
    if (!exampleId || !ready || done.current === exampleId) return;
    done.current = exampleId;
    router.replace("/app");
    void use(exampleId);
  }, [exampleId, ready, use, router]);
}
