/**
 * The channel-data chip says when the data it read was refreshed:
 * "Channel data @handle · updated Nov 21, 2:32 PM", in the viewer's zone and language.
 */
import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import en from "@/locales/en.json";

import { chipLabel, oldestStamp, updatedLabel } from "./accountSourceText";

const NOW = new Date("2026-11-21T15:00:00Z").getTime();
const STAMP = "2026-11-21T13:32:00+00:00";
const enIntl = createIntl({ locale: "en", messages: en, timeZone: "Europe/Warsaw" });

describe("the channel-data chip", () => {
  it("names one channel and its refresh time, on the user's clock", () => {
    expect(chipLabel(enIntl, ["@me"], [STAMP], NOW)).toBe("Channel data @me · updated Nov 21, 2:32 PM");
  });

  it("keeps the old words when the time is unknown, and the oldest time of several channels", () => {
    expect(chipLabel(enIntl, ["@me"], [undefined], NOW)).toBe("Channel data @me");
    expect(chipLabel(enIntl, ["@a", "@b"], [STAMP, "2026-11-20T08:10:00Z"], NOW)).toBe(
      "Your channel data · updated Nov 20, 9:10 AM",
    );
  });

  it("ignores a missing or broken stamp", () => {
    expect(oldestStamp([null, "not a date", undefined])).toBeNull();
    expect(updatedLabel(enIntl, "not a date", NOW)).toBe("");
  });
});
