import { describe, expect, it } from "vitest";
import { createIntl } from "react-intl";

import en from "@/locales/en.json";
import { ApiError } from "@/services/api";

import { apiErrorText, isDeliveryClaimConflict, refusalDetail, refusalText } from "./apiErrorText";

/** An error the server raised with a code (`back/app/services/coded_http_error.py`). */
function coded(status: number, detail: string, code: string, fields: Record<string, unknown> = {}) {
  return new ApiError(status, detail, { body: { ...fields, detail, code } });
}

const enIntl = createIntl({ locale: "en", messages: en });
// Another language: its lines come from the catalogue by code (here the English catalogue; no wording is tested).
const deIntl = createIntl({ locale: "de", messages: en });

describe("apiErrorText", () => {
  it("words the known errors in the app language, by their code", () => {
    const reconnect = coded(409, "Reconnect @maria before publishing", "reconnect_required", { handle: "maria" });
    expect(apiErrorText(reconnect, enIntl)).toBe("Reconnect @maria before publishing");
    expect(apiErrorText(reconnect, deIntl)).toBe(deIntl.formatMessage({ id: "api_error.reconnect_before_publishing" }, { handle: "@maria" }));

    const claimed = coded(409, "This post has a delivery scheduled for that account.", "delivery_claimed");
    expect(isDeliveryClaimConflict(claimed)).toBe(true);
    expect(apiErrorText(claimed, deIntl)).toBe(deIntl.formatMessage({ id: "api_error.delivery_claimed" }));
    const live = coded(409, "Part of this thread is already live.", "thread_part_live");
    expect(apiErrorText(live, deIntl)).toBe(deIntl.formatMessage({ id: "api_error.thread_part_live" }));
    const publishing = coded(409, "A delivery is publishing right now.", "delivery_publishing");
    expect(apiErrorText(publishing, deIntl)).toBe(deIntl.formatMessage({ id: "api_error.delivery_publishing" }));
    const unverified = coded(401, "Email not verified", "email_not_verified");
    expect(apiErrorText(unverified, deIntl)).toBe(deIntl.formatMessage({ id: "api_error.email_not_verified" }));
  });

  it("never decides by the server's words: the same sentence without a code is a plain status", () => {
    const reworded = new ApiError(409, "Reconnect @maria before publishing");
    expect(isDeliveryClaimConflict(new ApiError(409, "This post is already being published to that account."))).toBe(false);
    expect(apiErrorText(reworded, deIntl)).toBe(deIntl.formatMessage({ id: "api_error.conflict" }));
  });

  it("reads the code from a structured detail too", () => {
    const err = new ApiError(409, { code: "delivery_claimed", message: "x" });
    expect(err.code).toBe("delivery_claimed");
  });

  it("keeps the server's detail in English and never shows it to another language", () => {
    for (const status of [400, 401, 403, 404, 409, 422, 429, 500, 503]) {
      const err = new ApiError(status, "Cannot delete a scheduled post with status 'published'.");
      expect(apiErrorText(err, enIntl)).toBe("Cannot delete a scheduled post with status 'published'.");
      const line = apiErrorText(err, deIntl);
      expect(line).toBeTruthy();
      expect(line).not.toBe(err.detail);
    }
  });

  it("words the media library's refusals by code in every language, never as their JSON", () => {
    const full = new ApiError(429, {
      code: "media_library_full", metric: "library_bytes", current: 209_000_000, limit: 209_715_200,
      upgrade_message: "Your media library is full.",
    });
    const inUse = new ApiError(409, { code: "asset_in_use", message: "This file is in posts.", post_ids: ["p1"] });
    const failed = coded(503, "Couldn't delete the file from storage.", "media_delete_failed");
    for (const [err, id] of [
      [full, "api_error.media_library_full"],
      [inUse, "api_error.asset_in_use"],
      [failed, "api_error.media_delete_failed"],
    ] as const) {
      expect(apiErrorText(err, deIntl)).toBe(deIntl.formatMessage({ id }));
    }
    expect(apiErrorText(full, enIntl)).toBe(enIntl.formatMessage({ id: "api_error.media_library_full" }));
    expect(apiErrorText(inUse, enIntl)).not.toContain("{");
    // An unknown structured refusal reads its own message in English, never its JSON.
    expect(apiErrorText(new ApiError(409, { code: "other", message: "Plain words." }), enIntl)).toBe("Plain words.");
  });

  it("reads a network failure in the app language", () => {
    expect(apiErrorText(new TypeError("Failed to fetch"), enIntl)).toBe(enIntl.formatMessage({ id: "api_error.network" }));
    expect(apiErrorText(new TypeError("Failed to fetch"), deIntl)).toBe(deIntl.formatMessage({ id: "api_error.network" }));
    expect(apiErrorText(new Error("The file is empty."), enIntl)).toBe("The file is empty.");
    expect(apiErrorText("nope", deIntl)).toBeUndefined();
  });
});

describe("refusalText", () => {
  // Prod-shaped: a connect refused for want of a plan put its JSON in the toast.
  it("never shows a structured refusal's JSON to an English reader", () => {
    const lapsed = new ApiError(402, { code: "subscription_required", message: "Start your free trial to open Postory." });
    expect(refusalText(lapsed, enIntl, lapsed.detail, "Failed to connect Bluesky")).toBe("Start your free trial to open Postory.");
    const bare = new ApiError(400, { code: "unheard_of" });
    expect(refusalText(bare, enIntl, bare.detail, "Failed to connect Bluesky")).toBe("Failed to connect Bluesky");
  });

  it("keeps the server's plain sentence", () => {
    const plain = new ApiError(400, "Your X account is suspended");
    expect(refusalText(plain, enIntl, plain.detail, "Failed to connect X")).toBe("Your X account is suspended");
  });
});

describe("refusalDetail", () => {
  it("reads a 422's own sentence (which post setting it refused), nothing for any other failure", () => {
    const refused = coded(422, "These post settings are not valid for this network: title.", "network_settings_invalid", {
      platform: "youtube",
      errors: [{ field: "title", code: "invalid" }],
    });
    expect(refusalDetail(refused, enIntl)).toBe("These post settings are not valid for this network: title.");
    expect(refusalDetail(new ApiError(422, "title: String should have at most 100 characters"), enIntl)).toBe(
      "title: String should have at most 100 characters",
    );
    expect(refusalDetail(new ApiError(500, "Internal server error"), enIntl)).toBeUndefined();
    expect(refusalDetail(new ApiError(409, "It changed"), enIntl)).toBeUndefined();
    expect(refusalDetail(new TypeError("Failed to fetch"), enIntl)).toBeUndefined();
  });
});
