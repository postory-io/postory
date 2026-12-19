import { describe, expect, it } from "vitest"
import { ApiError } from "@/services/api"
import { createIntl } from "react-intl"
import { markApiNetworkFailure } from "@/services/api"
import enMessages from "@/locales/en.json"
import { apiErrorMessage, composerErrorText, isServerFailure } from "./composerApiMessage"

describe("composer API errors", () => {
  it("shows a server detail without exposing the request route", () => {
    const detail = "Could not save the post. Please try again."
    const error = new ApiError(500, detail, { method: "PUT", endpoint: "/api/sessions/private/posts/one", body: { detail } })
    expect(apiErrorMessage(error, "Save failed", createIntl({ locale: "en", messages: {} }))).toBe(detail)
  })

  it("never shows a raw server status text or a network error", () => {
    const bare = new ApiError(500, "Internal Server Error", { method: "PUT", endpoint: "/api/posts/p1", body: "Internal Server Error" })
    const gateway = new ApiError(502, "Bad Gateway", { method: "PUT", endpoint: "/api/posts/p1" })
    const offline = new TypeError("Failed to fetch")
    markApiNetworkFailure(offline)
    for (const err of [bare, gateway, offline]) {
      expect(apiErrorMessage(err, "Save failed", createIntl({ locale: "en", messages: {} }))).toBe("Save failed")
      expect(isServerFailure(err)).toBe(true)
    }
    // Our own 503 sentence (a JSON body) is still the user's reason.
    const busy = new ApiError(503, "Temporarily at capacity", { method: "PUT", endpoint: "/api/x", body: { detail: "Temporarily at capacity" } })
    expect(apiErrorMessage(busy, "Save failed", createIntl({ locale: "en", messages: {} }))).toBe("Temporarily at capacity")
    expect(isServerFailure(busy)).toBe(false)
  })

  it("words a composer write's 500 as its fallback and a stale tab's 409 in the user's language", () => {
    const { formatMessage } = createIntl({ locale: "en", messages: {} })
    const crash = new ApiError(500, "Internal server error", { method: "PUT", endpoint: "/api/posts/p1", body: { detail: "Internal server error" } })
    expect(composerErrorText(crash, "Save failed", formatMessage)).toBe("Save failed")
    const stale = new ApiError(409, "This post changed in the meantime. Reload to see it.", {
      method: "PUT", endpoint: "/api/posts/p1", body: { detail: "This post changed in the meantime. Reload to see it.", code: "post_changed", status: "draft" },
    })
    expect(composerErrorText(stale, "Save failed", formatMessage)).toBe(
      "This post was changed in another tab or app. Your text is still here — reload to see the newer version.",
    )
  })

  it("uses a plain fallback when the API has no detail", () => {
    const error = new ApiError(500, "", { method: "PUT", endpoint: "/api/sessions/private/posts/one" })
    expect(apiErrorMessage(error, "Save failed", createIntl({ locale: "en", messages: {} }))).toBe("Save failed")
  })

  it("names the account, count and limit of a first comment over its network's limit", () => {
    const { formatMessage } = createIntl({ locale: "en", messages: {} })
    const error = new ApiError(422, "The first comment is longer than this account's network allows.", {
      method: "PUT", endpoint: "/api/posts/p1",
      body: { code: "first_comment_too_long", handle: "alice", limit: 300, count: 320, platform: "bluesky" },
    })
    expect(composerErrorText(error, "Save failed", formatMessage)).toBe(
      "The first comment for @alice is 320 / 300 characters. Shorten it to save.",
    )
    // A network that names an account by name (catalog `handle_prefix` ""): no "@" (S5-T3 J).
    const named = new ApiError(422, "The first comment is longer than this account's network allows.", {
      method: "PUT", endpoint: "/api/posts/p1",
      body: { code: "first_comment_too_long", handle: "Ada Lovelace", limit: 1250, count: 1300, platform: "linkedin" },
    })
    expect(composerErrorText(named, "Save failed", formatMessage)).toBe(
      "The first comment for Ada Lovelace is 1300 / 1250 characters. Shorten it to save.",
    )
    const other = new ApiError(400, "Boom", { method: "PUT", endpoint: "/api/posts/p1", body: { detail: "Boom" } })
    expect(composerErrorText(other, "Save failed", formatMessage)).toBe("Boom")
  })

  it("reads a known code in the user's language, any other refusal as the server's sentence", () => {
    const en = createIntl({ locale: "en", messages: {} })
    // Another language: the catalogue's lines (the English ones here), never the server's English.
    const deIntl = createIntl({ locale: "de", messages: enMessages })
    const detail = "A delivery is publishing right now. Wait for it to finish, then try again."
    const publishing = new ApiError(409, detail, {
      method: "PUT", endpoint: "/api/posts/p1", body: { detail, code: "delivery_publishing" },
    })
    // English keeps the server's sentence; another language reads the catalogue line of the code.
    expect(composerErrorText(publishing, "Save failed", en.formatMessage, "en")).toBe(detail)
    expect(composerErrorText(publishing, "Save failed", deIntl.formatMessage, "de")).toBe(
      deIntl.formatMessage({ id: "api_error.delivery_publishing" }),
    )
    // An uncoded refusal's sentence says what to do: never a generic status line.
    const reattach = "An image or video on this post is no longer available. Re-attach it."
    const uncoded = new ApiError(400, reattach, { method: "PUT", endpoint: "/api/posts/p1", body: { detail: reattach } })
    expect(composerErrorText(uncoded, "Save failed", en.formatMessage, "en")).toBe(reattach)
    // A structured refusal reads its message, never its JSON.
    const structured = new ApiError(400, { message: "Shorten part 2." }, {
      method: "PUT", endpoint: "/api/posts/p1", body: { detail: { message: "Shorten part 2." } },
    })
    expect(composerErrorText(structured, "Save failed", en.formatMessage, "en")).toBe("Shorten part 2.")
    const blank = new ApiError(409, "", { method: "PUT", endpoint: "/api/posts/p1", body: { detail: "" } })
    expect(composerErrorText(blank, "Save failed", en.formatMessage, "en")).toBe("Save failed")
  })

  it("words capability_unsupported from its fields in the copy table's language, and multipart_unsupported", () => {
    const { formatMessage } = createIntl({ locale: "en", messages: {} })
    const refused = new ApiError(422, "LinkedIn doesn't allow a first comment", {
      method: "POST", endpoint: "/api/posts",
      body: { code: "capability_unsupported", network: "linkedin", capability: "first_comment", capability_state: "unsupported", connection_id: "c1" },
    })
    expect(composerErrorText(refused, "Save failed", formatMessage)).toBe("LinkedIn doesn't allow a first comment")
    const multipart = new ApiError(400, "LinkedIn does not support multipart posts", {
      method: "POST", endpoint: "/api/posts",
      body: { code: "multipart_unsupported", network: "linkedin", connection_id: "c1" },
    })
    expect(composerErrorText(multipart, "Save failed", formatMessage)).toBe("LinkedIn posts one part: give it its own version")
  })
})
