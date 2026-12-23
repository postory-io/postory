import { describe, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";

// `renderWithProviders`, not the bare `render` this file re-exports from
// testing-library: an answer row now renders `ViaAiAppChip`, which calls
// `useIntl` and throws outside an IntlProvider.
import { renderWithProviders, screen, within } from "@/test/render";
import type { AccountDataReceivedReply } from "@/types/accountData";

import {
  answeredParam,
  answerParam,
  ReceivedReplyList,
  receivedFilterFromQuery,
  type ReceivedFilter,
} from "./ReceivedReplyList";
import { hintOf } from "@/test/support/hint";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";

function reply(id: string, over: Partial<AccountDataReceivedReply> = {}): AccountDataReceivedReply {
  return {
    id,
    text: `@me_user reply ${id}`,
    permalink: `https://x.com/fan/status/${id}`,
    posted_at: "2026-09-14T10:00:00Z",
    timestamp: "2026-09-14T10:00:00Z",
    lang: "en",
    author: { id: "9", username: "fan", display_name: "Fan", avatar_url: null, followers: 3, verified: false },
    metrics: { likes: 0, reposts: 0, replies: 0, quotes: 0, views: 0 },
    media_type: null,
    media_urls: [],
    in_reply_to: {
      id: "100", kind: "post", text: "my post", posted_at: "2026-09-13T10:00:00Z",
      permalink: "https://x.com/i/web/status/100",
    },
    conversation_id: "100",
    answered: false,
    my_answer: null,
    low_quality: false,
    unavailable: false,
    ...over,
  };
}

function renderList(items: AccountDataReceivedReply[], filter: ReceivedFilter = "all", platform = "x") {
  const onFilterChange = vi.fn();
  renderWithProviders(
    <ReceivedReplyList
      items={items} loading={false} loadingMore={false} hasMore={false} error={null}
      onRetry={() => {}} onLoadMore={() => {}} searching="" onClearSearch={() => {}}
      filter={filter} onFilterChange={onFilterChange} ownAvatarUrl={null} ownUsername="me_user"
      platform={platform}
    />,
  );
  return { onFilterChange };
}

describe("ReceivedReplyList", () => {
  it("quotes the parent once per run of rows under it", () => {
    const other = { ...reply("x").in_reply_to, id: "200", text: "another post" };
    renderList([reply("1"), reply("2"), reply("3", { in_reply_to: other }), reply("4")]);

    const groups = screen.getAllByTestId("received-reply-group");
    expect(groups.map((g) => within(g).getAllByTestId("received-reply").length)).toEqual([2, 1, 1]);
    const parents = screen.getAllByTestId("received-reply-parent");
    expect(parents).toHaveLength(3);
    expect(parents[0]).toHaveAttribute("href", "https://x.com/i/web/status/100");
  });

  it("shows a Threads parent and provisional answer without invented links", () => {
    renderList([reply("threads-1", {
      permalink: "https://www.threads.com/@fan/post/reply",
      in_reply_to: {
        id: "123", kind: "post", text: "my Threads post",
        posted_at: "2026-09-13T10:00:00Z", permalink: null,
      },
      answered: true,
      my_answer: {
        id: "456", text: "Thanks", posted_at: "2026-09-14T11:00:00Z", permalink: null,
      },
    })]);
    const parent = screen.getByTestId("received-reply-parent");
    expect(parent).toHaveTextContent("my Threads post");
    expect(parent.tagName).toBe("DIV");
    expect(parent).not.toHaveAttribute("href");
    const answer = screen.getByTestId("received-reply-answer");
    expect(answer).toHaveTextContent("Thanks");
    expect(within(answer).queryByRole("link")).not.toBeInTheDocument();
    expect(within(answer).queryByRole("link", { name: /Open on X/ })).not.toBeInTheDocument();
  });

  it("links the time to X, strips X's mentions, and chips only the unanswered", () => {
    renderList([
      reply("1"),
      reply("2", {
        answered: true,
        metrics: { likes: 2, reposts: 0, replies: 1, quotes: 0, views: 0 },
        my_answer: { id: "9", text: "@fan thanks", posted_at: null, permalink: "https://x.com/me/status/9" },
      }),
    ]);
    const [open, done] = screen.getAllByTestId("received-reply");

    expect(open).toHaveTextContent("reply 1");
    expect(open).not.toHaveTextContent("@me_user");
    expect(within(open).getByTestId("received-reply-unanswered")).toHaveTextContent("Unanswered");
    const timeLink = within(open).getAllByRole("link", { name: /^Open on X/ })[0];
    expect(timeLink).toHaveAttribute("href", "https://x.com/fan/status/1");
    expect(hintOf(timeLink)).toBe("Open on X");
    // Every metric at 0: no footer at all.
    expect(within(open).queryByTestId("received-reply-metrics")).not.toBeInTheDocument();

    expect(within(done).queryByTestId("received-reply-unanswered")).not.toBeInTheDocument();
    expect(within(done).getByTestId("received-reply-answer")).toHaveTextContent("thanks");
    expect(within(done).getByTestId("received-reply-answer")).not.toHaveTextContent("@fan");
    expect(within(done).getByTestId("received-reply-metrics")).toHaveTextContent(/^2likes1reply$/);
  });

  it("names the channel's own network on an Instagram comment's links, never X", () => {
    const post = "https://www.instagram.com/p/ABC123/";
    renderList(
      [reply("17800000000000001", {
        text: "love it",
        permalink: post,
        in_reply_to: { id: "17900000000000001", kind: "post", text: "photo post",
                       posted_at: "2026-09-13T10:00:00Z", permalink: post },
        answered: true,
        my_answer: { id: "17800000000000009", text: "thank you!", posted_at: "2026-09-14T11:00:00Z", permalink: null },
      })],
      "all",
      "instagram",
    );
    const parent = screen.getByTestId("received-reply-parent");
    expect(parent).toHaveAttribute("href", post);
    expect(hintOf(parent)).toBe("Open on Instagram");
    const timeLink = screen.getByRole("link", { name: /^Open on Instagram/ });
    expect(timeLink).toHaveAttribute("href", post);
    expect(screen.queryByRole("link", { name: /Open on X/ })).not.toBeInTheDocument();
    expect(screen.getByTestId("received-reply-answer")).toHaveTextContent("thank you!");
  });

  it("names a commenter known only by a name once, never \"@Olena K\"", () => {
    setNetworksCatalog(networksCatalog());
    renderList([
      reply("fb-1", { author: { id: "7", username: "Olena K", display_name: null, avatar_url: null, followers: 0, verified: false } }),
      reply("x-1"),
    ], "all", "facebook");
    const [fb, x] = screen.getAllByTestId("received-reply");
    expect(fb).toHaveTextContent("Olena K");
    expect(fb).not.toHaveTextContent("@Olena K");
    expect(x).toHaveTextContent("Fan");
    setNetworksCatalog(null);
  });

  it("after a refresh that found none, says none came in the last 7 days, with the refresh time", () => {
    renderWithProviders(
      <ReceivedReplyList
        items={[]} loading={false} loadingMore={false} hasMore={false} error={null}
        onRetry={() => {}} onLoadMore={() => {}} searching="" onClearSearch={() => {}}
        filter="all" onFilterChange={() => {}} ownAvatarUrl={null} ownUsername="me_user"
        platform="facebook" refreshedAt={new Date(Date.now() - 5 * 60_000).toISOString()}
      />,
    );
    const empty = screen.getByTestId("received-empty");
    expect(empty).toHaveTextContent("No comments in the last 7 days");
    expect(empty).not.toHaveTextContent("Comments appear after a refresh");
  });

  it("switches the answered filter, and offers the way back from an empty one", async () => {
    const user = userEvent.setup();
    const { onFilterChange } = renderList([], "unanswered");

    expect(screen.getByTestId("received-filter-unanswered")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("received-filter-empty")).toHaveTextContent("No unanswered replies");
    await user.click(screen.getByRole("button", { name: "Show all" }));
    expect(onFilterChange).toHaveBeenCalledWith("all");
    await user.click(screen.getByTestId("received-filter-answered"));
    expect(onFilterChange).toHaveBeenCalledWith("answered");
  });

  it("offers Failed to send, which Home's failed-replies row opens", async () => {
    const user = userEvent.setup();
    const { onFilterChange } = renderList([], "failed");

    expect(screen.getByTestId("received-filter-failed")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("received-filter-empty")).toHaveTextContent(
      "No replies with an answer that failed to send.",
    );
    expect(receivedFilterFromQuery("failed")).toBe("failed");
    expect(receivedFilterFromQuery(null)).toBe("all");
    expect(answeredParam("failed")).toBeUndefined();
    expect(answerParam("failed")).toBe("failed");
    expect(answerParam("unanswered")).toBeUndefined();
    await user.click(screen.getByRole("button", { name: "Show all" }));
    expect(onFilterChange).toHaveBeenCalledWith("all");
  });
});
