/** What the channel-data chip says it read: a named period by its days, days back as days, and no "last 0 days". */
import { fireEvent, render, screen } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { describe, expect, it } from "vitest";

import en from "@/locales/en.json";
import { transformAccountSources, type BackendAccountSource } from "@/services/accountSources";

import { AccountSourceChip } from "./AccountSourceChip";

const source = (fields: Partial<BackendAccountSource>): BackendAccountSource => ({ account_id: "c1", kind: "performance", days: 31, ...fields });

describe("the channel-data chip's list", () => {
  it("says the period each read covered", () => {
    const sources = transformAccountSources([
      source({ since: "2026-10-01", until: "2026-10-31" }),
      source({ kind: "top_posts", count: 10, since: "2026-11-30", until: "2026-11-30" }),
      source({}),
      source({ kind: "received_replies", count: 2, days: null }),
    ])!;
    render(
      <IntlProvider locale="en" messages={en}>
        <AccountSourceChip sources={sources} accounts={[]} />
      </IntlProvider>,
    );
    fireEvent.click(screen.getByTestId("account-source-chip"));

    const lines = screen.getAllByRole("listitem").map((item) => item.textContent?.replace(/\s/g, " "));
    expect(lines).toEqual([
      expect.stringContaining("Your numbers, Oct 1 – 31, 2026"),
      expect.stringContaining("Top 10 posts, Nov 30, 2026"),
      expect.stringContaining("Your numbers, last 31 days"),
      expect.stringContaining("2 replies you received"),
    ]);
    expect(lines[3]).not.toContain("last");
  });
});
