/**
 * The tip picker, without React: which tip a chat may show, where, and when.
 * `useTipEngine` only adds storage and the fetches that fill `TipContext`.
 */
import { describe, expect, it, vi } from "vitest";
import en from "@/locales/en.json";

import { TIPS, type TipContext, type TipDefinition } from "./tipDefinitions";
import {
  MAX_TIPS_PER_CHAT,
  filterEligible,
  hoursToMs,
  pickLeastShown,
  recordShown,
  selectTip,
  type ChatTipState,
  type TipTrackerData,
} from "./tipSelection";

const NOW = 1_800_000_000_000;

/** A settled user with every tip's condition on the "don't show" side. */
function ctx(overrides: Partial<TipContext> = {}): TipContext {
  return {
    surface: "posts",
    studioSource: null,
    hasPublishAccount: false,
    hasDataAccount: false,
    dataRefreshedRecently: false,
    hasImportedPosts: false,
    chatPostCount: 0,
    publishAccountsCount: 0,
    hasSlotsAccount: false,
    hasAiApp: null,
    telegramConnected: true,
    ...overrides,
  };
}

function emptyTracker(): TipTrackerData {
  return { lastShownAt: 0, tips: {} };
}

/** Every tip already at its cap, except the ids listed. */
function trackerExcept(ids: Array<number | string>): TipTrackerData {
  const tips: TipTrackerData["tips"] = {};
  for (const tip of TIPS) {
    if (!ids.includes(tip.id)) tips[tip.id] = { showCount: 999, lastShownAt: 0 };
  }
  return { lastShownAt: 0, tips };
}

function freshChat(): ChatTipState {
  return { tipsShown: 0, guaranteedDone: false, lastShownTip: false };
}

async function eligibleIds(context: TipContext, tracker = emptyTracker()) {
  return (await filterEligible(TIPS, context, tracker, NOW)).map((t) => t.id);
}

function tip(id: number): TipDefinition {
  return TIPS.find((t) => t.id === id)!;
}

describe("tip set", () => {
  it("has unique ids and no retired id", () => {
    const ids = TIPS.map((t) => t.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const retired of [8, 9, 10, 12, 13, 14, 15, 16, 18, 21, 22, 23, 24, 25, 26, 31, 33, 34]) expect(ids).not.toContain(retired);
  });

  it("guarantees exactly 1, 11 and 30, in that order", () => {
    expect(TIPS.filter((t) => t.guaranteed).map((t) => t.id)).toEqual([1, 11, 30]);
  });

  it("offers refreshed tips to a user whose old catalogue is exhausted", async () => {
    const oldTracker: TipTrackerData = { lastShownAt: 0, tips: Object.fromEntries(
      [1, 4, 8, 11, 17, 19, 20, 21, 22, 23, 24, 25, 26, 30, 31, 32, 33, 34]
        .map((id) => [id, { showCount: 999, lastShownAt: NOW }]),
    ) };
    const eligible = await eligibleIds(ctx({ hasPublishAccount: true, hasSlotsAccount: true, publishAccountsCount: 2 }), oldTracker);
    expect(eligible).toContain(39);
    expect(eligible).toContain(40);
    expect(oldTracker.tips[8].showCount).toBe(999);
  });

  it("resolves every current tip and link", () => {
    for (const tip of TIPS) {
      for (const message of [tip.content.text, tip.content.link?.label].filter((m) => !!m)) {
        expect(en[message.id as keyof typeof en]).toBe(message.defaultMessage);
      }
    }
    expect(Object.keys(en).filter((id) => id.startsWith("chat_tips.profile_audit"))).toEqual([]);
  });

  it("keeps every link on an in-app path", () => {
    for (const t of TIPS) {
      if (t.content.link) expect(t.content.link.href.startsWith("/")).toBe(true);
    }
  });
});

describe("surfaces", () => {
  it("offers web search only in Post assistant mode", async () => {
    expect(await eligibleIds(ctx({ studioSource: "assist" }))).toContain(20);
    expect(await eligibleIds(ctx({ studioSource: "idea" }))).not.toContain(20);
    expect(await eligibleIds(ctx({ studioSource: null }))).not.toContain(20);
  });
});

describe("conditions", () => {
  const cases: Array<[number, Partial<TipContext>, Partial<TipContext>]> = [
    [1, { hasPublishAccount: false }, { hasPublishAccount: true }],
    [11, { chatPostCount: 1 }, { chatPostCount: 0 }],
    [17, { hasPublishAccount: true }, { hasPublishAccount: false }],
    [37, { hasPublishAccount: true }, { hasPublishAccount: false }],
    [38, { hasImportedPosts: true }, { hasImportedPosts: false }],
    [39, { hasPublishAccount: true, hasSlotsAccount: true }, { hasPublishAccount: false, hasSlotsAccount: true }],
    [39, { hasPublishAccount: true, hasSlotsAccount: true }, { hasPublishAccount: true, hasSlotsAccount: false }],
    [40, { publishAccountsCount: 2 }, { publishAccountsCount: 1 }],
    [41, { studioSource: "assist", hasDataAccount: true }, { studioSource: "idea", hasDataAccount: true }],
    [41, { studioSource: "assist", hasDataAccount: true }, { studioSource: "assist", hasDataAccount: false }],
    [44, { hasDataAccount: true }, { hasDataAccount: false }],
    [46, { hasPublishAccount: true }, { hasPublishAccount: false }],
    [47, { hasPublishAccount: true }, { hasPublishAccount: false }],
    [48, { studioSource: "idea" }, { studioSource: "link" }],
    [19, { telegramConnected: false }, { telegramConnected: true }],
    [30, { hasPublishAccount: true, hasAiApp: false }, { hasPublishAccount: true, hasAiApp: true }],
    [30, { hasPublishAccount: true, hasAiApp: false }, { hasPublishAccount: false, hasAiApp: false }],
    [49, { hasPublishAccount: true, hasAiApp: true }, { hasPublishAccount: true, hasAiApp: false }],
    [49, { hasPublishAccount: true, hasAiApp: true }, { hasPublishAccount: false, hasAiApp: true }],
    [32, { hasDataAccount: true, dataRefreshedRecently: false }, { hasDataAccount: true, dataRefreshedRecently: true }],
    [32, { hasDataAccount: true }, { hasDataAccount: false }],
  ];

  it.each(cases)("tip %s shows when it applies and hides when it does not", async (id, on, off) => {
    expect(await eligibleIds(ctx(on))).toContain(id);
    expect(await eligibleIds(ctx(off))).not.toContain(id);
  });

  it("hides every tip that reads a signal whose request failed, whichever way round it asks", async () => {
    const unknown = ctx({
      hasAiApp: null,
      telegramConnected: null,
      hasPublishAccount: true,
    });
    const ids = await eligibleIds(unknown);
    for (const id of [19, 30, 49]) expect(ids).not.toContain(id);
  });

  it("skips a tip whose condition throws instead of failing the whole pick", async () => {
    const broken: TipDefinition = {
      ...tip(4),
      id: "broken",
      condition: () => {
        throw new Error("boom");
      },
    };
    const eligible = await filterEligible([broken, tip(4)], ctx(), emptyTracker(), NOW);
    expect(eligible.map((t) => t.id)).toEqual([4]);
  });
});

describe("caps and cooldowns", () => {
  it("drops a tip at its show cap", async () => {
    const tracker: TipTrackerData = {
      lastShownAt: 0,
      tips: { 4: { showCount: tip(4).maxShows, lastShownAt: 0 } },
    };
    expect(await eligibleIds(ctx(), tracker)).not.toContain(4);
  });

  it("drops a tip inside its own cooldown and brings it back after", async () => {
    const shownAt = (hoursAgo: number): TipTrackerData => ({
      lastShownAt: 0,
      tips: { 36: { showCount: 1, lastShownAt: NOW - hoursToMs(hoursAgo) } },
    });
    expect(await eligibleIds(ctx(), shownAt(tip(36).cooldownHours - 1))).not.toContain(36);
    expect(await eligibleIds(ctx(), shownAt(tip(36).cooldownHours + 1))).toContain(36);
  });

  it("picks among the least-shown tips only", () => {
    const tracker: TipTrackerData = {
      lastShownAt: 0,
      tips: { 4: { showCount: 1, lastShownAt: 0 }, 36: { showCount: 0, lastShownAt: 0 } },
    };
    expect(pickLeastShown([tip(4), tip(36)], tracker, () => 0.99).id).toBe(36);
  });

  it("records a show on the tip and on the global clock", () => {
    const next = recordShown(emptyTracker(), tip(4), NOW);
    expect(next.lastShownAt).toBe(NOW);
    expect(next.tips["4"]).toEqual({ showCount: 1, lastShownAt: NOW });
    expect(recordShown(next, tip(4), NOW + 1).tips["4"].showCount).toBe(2);
  });
});

describe("selectTip", () => {
  const opts = { now: NOW, random: () => 0 };

  it("serves guaranteed tips in declaration order: 1, then 11, then 30", async () => {
    const newUser = ctx({ hasPublishAccount: false, hasAiApp: false, chatPostCount: 1 });
    const load = () => Promise.resolve(newUser);
    let tracker = emptyTracker();
    const served: Array<number | string> = [];
    for (let chat = 0; chat < 3; chat++) {
      if (chat === 2) newUser.hasPublishAccount = true;
      const picked = await selectTip("posts", load, tracker, freshChat(), opts);
      served.push(picked!.id);
      tracker = recordShown(tracker, picked!, NOW);
    }
    expect(served).toEqual([1, 11, 30]);
  });

  it("serves at most one guaranteed tip per chat", async () => {
    const chat = { ...freshChat(), guaranteedDone: true };
    const tracker = { ...trackerExcept([1]), lastShownAt: NOW };
    const load = () => Promise.resolve(ctx({ hasPublishAccount: false }));
    expect(await selectTip("posts", load, tracker, chat, opts)).toBeNull();
  });

  it("stops after the per-chat cap without building the context", async () => {
    const load = vi.fn(() => Promise.resolve(ctx()));
    const chat = { ...freshChat(), tipsShown: MAX_TIPS_PER_CHAT };
    expect(await selectTip("posts", load, emptyTracker(), chat, opts)).toBeNull();
    expect(load).not.toHaveBeenCalled();
  });

  it("fetches nothing when the global cooldown blocks a normal tip", async () => {
    const load = vi.fn(() => Promise.resolve(ctx()));
    const tracker = { ...trackerExcept([4]), lastShownAt: NOW - hoursToMs(1) };
    expect(await selectTip("posts", load, tracker, freshChat(), opts)).toBeNull();
    expect(load).not.toHaveBeenCalled();
  });

  it("fetches nothing when the probability roll says no", async () => {
    const load = vi.fn(() => Promise.resolve(ctx()));
    const picked = await selectTip("posts", load, trackerExcept([4]), freshChat(), {
      now: NOW,
      random: () => 0.99,
    });
    expect(picked).toBeNull();
    expect(load).not.toHaveBeenCalled();
  });

  it("builds the context once even when both paths need it", async () => {
    const load = vi.fn(() => Promise.resolve(ctx({ hasPublishAccount: true })));
    // Tip 1 is an unseen guaranteed tip, but this user has connectors: the
    // guaranteed path loads the context, finds nothing, and the normal path reuses it.
    const picked = await selectTip("posts", load, trackerExcept([1, 4]), freshChat(), opts);
    expect(picked?.id).toBe(4);
    expect(load).toHaveBeenCalledTimes(1);
  });
});
