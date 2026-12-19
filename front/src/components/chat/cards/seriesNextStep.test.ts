/** A made part of a video in parts: its card asks for the next part, or the join after the last. */
import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import enMessages from "@/locales/en.json";
import { videoCard } from "@/services/actionCards";
import type { ChatVideoCard } from "@/types/session";

import { seriesNextStep } from "./VideoResultCard";

const intl = createIntl({ locale: "en", messages: enMessages });
const withSeries = (series: ChatVideoCard["series"]) => ({ series }) as ChatVideoCard;

describe("seriesNextStep", () => {
  it("asks for the next part, then the join after the last", () => {
    expect(seriesNextStep(withSeries({ title: "Morning", part: 1, of: 2 }), intl)).toEqual({
      label: "Make part 2", text: "Make part 2 of “Morning”." });
    expect(seriesNextStep(withSeries({ title: "", part: 2, of: 2 }), intl)).toEqual({
      label: "Join the parts", text: "Join the 2 parts of “the video”." });
  });

  it("says nothing off a series", () => {
    expect(seriesNextStep(withSeries(null), intl)).toBeNull();
    expect(seriesNextStep(withSeries({ title: "x", part: 1, of: 1 }), intl)).toBeNull();
    expect(seriesNextStep(withSeries({ title: "x", part: 3, of: 2 }), intl)).toBeNull();
  });

  it("reads the backend card's series", () => {
    const card = videoCard({ series: { title: "Morning", part: 1, of: 2 } } as Parameters<typeof videoCard>[0]);
    expect(card.series).toEqual({ title: "Morning", part: 1, of: 2 });
    expect(videoCard({} as Parameters<typeof videoCard>[0]).series).toBeNull();
  });
});
