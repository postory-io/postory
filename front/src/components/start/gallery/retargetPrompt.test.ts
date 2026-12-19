import { describe, expect, it } from "vitest";

import { retargetPrompt } from "./retargetPrompt";

describe("retargetPrompt", () => {
  const carousel = { prompt: "Make a 4-slide Threads carousel: a 4-step morning routine", select: null, network: "threads" as const };

  it("names the picked account's network in place of the example's", () => {
    expect(retargetPrompt(carousel, "instagram").text).toBe("Make a 4-slide Instagram carousel: a 4-step morning routine");
  });

  it("keeps the prompt with no account, the same network, or no mention of it", () => {
    expect(retargetPrompt(carousel, null).text).toBe(carousel.prompt);
    expect(retargetPrompt(carousel, "threads").text).toBe(carousel.prompt);
    const plain = { prompt: "A short post about why I write first drafts by hand.", select: null, network: "threads" as const };
    expect(retargetPrompt(plain, "x").text).toBe(plain.prompt);
  });

  it("fixes the article and moves the selection after the network", () => {
    expect(retargetPrompt({ prompt: "Make an X post with 4 slides", select: null, network: "x" }, "threads").text)
      .toBe("Make a Threads post with 4 slides");
    expect(retargetPrompt({ prompt: "Write a LinkedIn post", select: null, network: "linkedin" }, "instagram").text)
      .toBe("Write an Instagram post");
    const prompt = "Write a Threads post for our new podcast episode: https://quietdesk.fm/42";
    const link: [number, number] = [prompt.indexOf("https://"), prompt.length];
    const fit = retargetPrompt({ prompt, select: link, network: "threads" }, "bluesky");
    expect(fit.text.slice(...fit.select!)).toBe("https://quietdesk.fm/42");
  });

  it("never touches an X inside another word", () => {
    const p = { prompt: "Write a 5-post X thread for Xbox fans", select: null, network: "x" as const };
    expect(retargetPrompt(p, "bluesky").text).toBe("Write a 5-post Bluesky thread for Xbox fans");
  });
});
