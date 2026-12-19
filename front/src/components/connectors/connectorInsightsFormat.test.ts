import { describe, expect, it } from "vitest";
import { createIntl } from "react-intl";

import { networkOf, openOnLabel } from "./connectorInsightsFormat";

const intl = createIntl({ locale: "en", messages: {} });

describe("networkOf", () => {
  it("names the channel's network by its platform, never by a link's host", () => {
    expect(networkOf("instagram")).toBe("Instagram");
    expect(networkOf("facebook")).toBe("Facebook");
    expect(networkOf("linkedin")).toBe("LinkedIn");
    expect(networkOf("bluesky")).toBe("Bluesky");
    expect(networkOf("x")).toBe("X");
    expect(openOnLabel(intl, "threads")).toBe("Open on Threads");
    expect(openOnLabel(intl, "instagram")).toBe("Open on Instagram");
  });
});
