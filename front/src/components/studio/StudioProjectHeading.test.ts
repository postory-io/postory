import { describe, expect, it } from "vitest";
import { createIntl } from "react-intl";
import { studioProjectHeading } from "./StudioProjectHeading";

const session = (messages: { type: string; content: string }[]) =>
  ({ messages, studioSource: "idea", createdVia: null }) as never;

describe("studioProjectHeading", () => {
  // The feed sends an untitled chat's title empty (studio_projects.py):
  // the header labels it, never blank.
  it("labels an empty title", () => {
    const en = createIntl({ locale: "en", messages: {} });
    expect(studioProjectHeading(session([]), "", en).projectTitle).toBe("Untitled chat");
  });

  it("takes the first user line when there is one, and a real title over both", () => {
    const en = createIntl({ locale: "en", messages: {} });
    const withText = session([{ type: "user", content: "Launch week\nmore" }]);
    expect(studioProjectHeading(withText, "", en).projectTitle).toBe("Launch week");
    expect(studioProjectHeading(withText, "Named", en).projectTitle).toBe("Named");
  });
});
