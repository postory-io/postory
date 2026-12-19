import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import { formatCreditBalance } from "./creditBalance";

describe("formatCreditBalance", () => {
  const en = createIntl({ locale: "en", messages: {} });
  const de = createIntl({ locale: "de", messages: {} });

  it("keeps up to two decimals and never floors", () => {
    expect(formatCreditBalance(en, 5108.77)).toBe("5,108.77");
    expect(formatCreditBalance(en, 5518.5)).toBe("5,518.5");
    expect(formatCreditBalance(en, 400)).toBe("400");
    expect(formatCreditBalance(en, 166.666)).toBe("166.67");
  });

  it("writes the figure in the app's language", () => {
    const expected = new Intl.NumberFormat("de", { maximumFractionDigits: 2 }).format(5108.77);
    expect(formatCreditBalance(de, 5108.77)).toBe(expected);
    expect(expected).not.toBe("5,108.77");
  });
});
