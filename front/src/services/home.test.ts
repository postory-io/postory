import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";

import { getHomeAttention } from "./home";

describe("getHomeAttention", () => {
  it("maps the strip's wire shape into the camelCase model", async () => {
    server.use(
      http.get(api("/api/home/attention"), () => HttpResponse.json({
        scope_connection_id: null,
        attention: [{ key: "reconnect", count: 1 }, { key: "failed_replies", count: 2 }],
        accounts: [{
          connection_id: "c1", platform: "threads", handle: "me", display_name: "Me",
          avatar_url: null, needs_reconnect: true, reconnect_reason: "revoked",
          suspended: false, processing_status: "completed", auth_variant: null,
        }],
        failed_replies: [{ connection_id: "c1", handle: "me", platform: "threads", count: 2 }],
        stale_styles: [{ connection_id: "c1", handle: "me", platform: "threads", refreshed_at: "2026-09-01T10:00:00Z" }],
        unanswered_comments: [{ connection_id: "c1", count: 5 }],
      })),
    );

    expect(await getHomeAttention()).toEqual({
      scopeConnectionId: null,
      attention: [{ key: "reconnect", count: 1 }, { key: "failed_replies", count: 2 }],
      accounts: [{
        connectionId: "c1", platform: "threads", handle: "me", displayName: "Me",
        avatarUrl: null, needsReconnect: true, reconnectReason: "revoked",
        suspended: false, processingStatus: "completed", authVariant: null,
      }],
      failedReplies: [{ connectionId: "c1", handle: "me", platform: "threads", count: 2 }],
      staleStyles: [{ connectionId: "c1", handle: "me", platform: "threads", refreshedAt: "2026-09-01T10:00:00Z" }],
      unansweredComments: [{ connectionId: "c1", count: 5 }],
    });
  });

  it("reads an unknown reconnect reason as none", async () => {
    server.use(
      http.get(api("/api/home/attention"), () => HttpResponse.json({
        accounts: [{ connection_id: "c1", platform: "x", needs_reconnect: true, reconnect_reason: "weird", suspended: false }],
      })),
    );

    const [account] = (await getHomeAttention()).accounts;

    expect(account).toMatchObject({ reconnectReason: null, handle: null, processingStatus: null });
  });
});
