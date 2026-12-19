import { act, render, screen } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { describe, expect, it, vi } from "vitest";

import { expectedSecondsOf, VideoProgress, videoMakingShare } from "./VideoMakingFrame";

function progress(props: Partial<Parameters<typeof VideoProgress>[0]> & { ago: number }) {
  const { ago, ...rest } = props;
  render(
    <IntlProvider locale="en">
      <VideoProgress status="running" startedAt={Date.now() - ago * 1000} testId="p" destination="chat" model="Grok Imagine Lite" {...rest} />
    </IntlProvider>,
  );
}

describe("the video making frame", () => {
  it("fills over the expected time, slowing, and never reaches full while making", () => {
    expect(videoMakingShare(0, 40)).toBe(0);
    expect(videoMakingShare(20, 40)).toBeGreaterThan(0.5);
    expect(videoMakingShare(40, 40)).toBeCloseTo(0.92);
    expect(videoMakingShare(4000, 40)).toBeLessThan(1);
    expect(videoMakingShare(80, 40)).toBeGreaterThan(videoMakingShare(60, 40));
  });

  it("says what the model is doing, the time against the usual one, and the usual time above", () => {
    progress({ ago: 33, expectedSeconds: 40 });
    expect(screen.getByTestId("video-making-frame")).toHaveStyle({ aspectRatio: "2.2" }); // one low wide rectangle whatever the clip's shape
    expect(screen.getByTestId("video-making-frame")).toContainElement(screen.getByTestId("p-step")); // the status line sits over the frame
    expect(screen.getByTestId("p-step").textContent).toBe("Grok Imagine Lite is making your clip");
    expect(screen.getByTestId("p-elapsed").textContent).toBe("0:33 / ~0:40");
    expect(screen.getByTestId("p-heading").textContent).toBe("Making your video · usually about 40 s");
  });

  it("past the usual time says it is slow, and past 3 min where it will appear", () => {
    progress({ ago: 200, expectedSeconds: 40, destination: "library" });
    expect(screen.getByTestId("p-step").textContent).toBe("Taking longer than usual — still working");
    expect(screen.getByTestId("p-elapsed").textContent).toBe("3:20");
    expect(screen.getByTestId("p-leave").textContent).toBe("You can leave; it'll appear in your library");
  });

  it("with no usual time keeps 1–5 min above and times against a minute; saving names where it goes", () => {
    progress({ ago: 10, status: "finalizing", destination: "post" });
    expect(screen.getByTestId("p-heading").textContent).toBe("Making your video… 1–5 min");
    expect(screen.getByTestId("p-step").textContent).toBe("Saving to the post…");
    expect(screen.getByTestId("p-elapsed").textContent).toBe("0:10 / ~1:00");
  });

  it("keeps the actual saving stage visible after the usual generation time", () => {
    progress({ ago: 200, status: "finalizing", expectedSeconds: 40 });
    expect(screen.getByTestId("p-step").textContent).toBe("Saving to the chat…");
  });

  it("reads the expected time a generation carries, in either spelling", () => {
    expect(expectedSecondsOf({ expectedSeconds: 45 })).toBe(45);
    expect(expectedSecondsOf({ expected_seconds: 30 })).toBe(30);
    expect(expectedSecondsOf({})).toBeNull();
    expect(expectedSecondsOf(null)).toBeNull();
  });

  it("runs when the newest of the entries one call brings says it is in view (mounted below the fold, scrolled in)", () => {
    let report: (entries: Array<{ isIntersecting: boolean }>) => void = () => {};
    vi.stubGlobal("IntersectionObserver", class {
      constructor(cb: typeof report) { report = cb; }
      observe() {}
      disconnect() {}
    });
    try {
      progress({ ago: 5 });
      const frame = screen.getByTestId("video-making-frame");
      act(() => report([{ isIntersecting: false }, { isIntersecting: true }]));
      expect(frame).not.toHaveAttribute("data-paused");
      act(() => report([{ isIntersecting: true }, { isIntersecting: false }]));
      expect(frame).toHaveAttribute("data-paused");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
