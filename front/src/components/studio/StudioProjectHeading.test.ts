import { describe, expect, it } from "vitest";
import { createIntl } from "react-intl";
import { studioProjectHeading } from "./StudioProjectHeading";

const session = (messages: { type: string; content: string }[], title: string | null = null) =>
  ({ title, messages, studioSource: "idea", createdVia: null }) as never;

describe("studioProjectHeading", () => {
  // An untitled chat has no stored name: the header labels it, never blank.
  it("labels an untitled chat", () => {
    const en = createIntl({ locale: "en", messages: {} });
    expect(studioProjectHeading(session([]), en).projectTitle).toBe("Untitled chat");
  });

  it("takes the first user line when there is one, and a real title over both", () => {
    const en = createIntl({ locale: "en", messages: {} });
    const messages = [{ type: "user", content: "Launch week\nmore" }];
    expect(studioProjectHeading(session(messages), en).projectTitle).toBe("Launch week");
    expect(studioProjectHeading(session(messages, "Named"), en).projectTitle).toBe("Named");
  });
});
