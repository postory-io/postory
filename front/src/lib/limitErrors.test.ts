import { expect, it, vi } from "vitest";

// The API facade is a supported mock boundary. An independent class catches an
// accidental import from apiError.ts even though the real facade re-exports it.
vi.mock("@/services/api", () => ({
  ApiError: class ApiError extends Error {
    constructor(public status: number, public detailData: Record<string, unknown>) {
      super("facade test error");
    }
  },
  isLimitErrorDetail: (detail: Record<string, unknown>) => detail?.code === "credit_limit",
}));

import { ApiError } from "@/services/api";
import { extractLimitDetail } from "./limitErrors";

it("uses the facade's error class and guard so consumer mocks keep intercepting limits", () => {
  const detail = { code: "credit_limit", balance: 0, cost: 10 };
  expect(extractLimitDetail(new ApiError(429, detail))).toBe(detail);
});
