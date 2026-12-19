import type { IntlShape, MessageDescriptor } from "react-intl";
import type { AccountDataStream, AccountDataStreamCoverage } from "@/types/accountData";

/*
 * The account Data page's per-tab text: tab names, coverage lines, search
 * placeholders and the tab ids `?tab=` may name. Moved out of `page.tsx` to keep
 * it under the line cap; pure, no React. Every word is a catalogue message:
 * the drawer's own labels (`dataStreamLabels.ts`) are not read here.
 */

/** What a coverage line counts. */
export type CoverageNoun =
  | "posts"
  | "replies"
  | "received_replies"
  | "match"
  | "unanswered"
  | "answered"
  | "failed";

/** `312 posts` / `…`: `{count}` is the formatted total, `{n}` the number its plural reads. */
export function countLabel(intl: IntlShape, noun: CoverageNoun, total: number): string {
  switch (noun) {
    case "posts":
      return intl.formatMessage({ id: "connectors.data.count.posts", defaultMessage: "{count} {n, plural, one {post} other {posts}}" }, { count: intl.formatNumber(total), n: total });
    case "replies":
      return intl.formatMessage({ id: "connectors.data.count.replies", defaultMessage: "{count} {n, plural, one {reply} other {replies}}" }, { count: intl.formatNumber(total), n: total });
    case "received_replies":
      return intl.formatMessage({ id: "connectors.data.count.received_replies", defaultMessage: "{count} {n, plural, one {comment} other {comments}}" }, { count: intl.formatNumber(total), n: total });
    case "match":
      return intl.formatMessage({ id: "connectors.data.count.match", defaultMessage: "{count} {n, plural, one {match} other {matches}}" }, { count: intl.formatNumber(total), n: total });
    case "unanswered":
      return intl.formatMessage({ id: "connectors.data.count.unanswered", defaultMessage: "{count} {n, plural, one {unanswered reply} other {unanswered replies}}" }, { count: intl.formatNumber(total), n: total });
    case "answered":
      return intl.formatMessage({ id: "connectors.data.count.answered", defaultMessage: "{count} {n, plural, one {answered reply} other {answered replies}}" }, { count: intl.formatNumber(total), n: total });
    case "failed":
      return intl.formatMessage({ id: "connectors.data.count.failed", defaultMessage: "{count} {n, plural, one {failed reply} other {failed replies}}" }, { count: intl.formatNumber(total), n: total });
  }
}

/** `Mar 3` this year, `Mar 3, 2025` before it — in the app locale. */
function shortDay(intl: IntlShape, iso: string): string {
  const date = new Date(iso);
  const sameYear = date.getFullYear() === new Date().getFullYear();
  return intl.formatDate(date, { month: "short", day: "numeric", ...(sameYear ? {} : { year: "numeric" }) });
}

/** `312 posts · oldest Mar 3` — nothing when the stream is empty. */
export function coverageLine(
  coverage: AccountDataStreamCoverage | undefined,
  noun: CoverageNoun,
  intl: IntlShape,
): string | undefined {
  if (!coverage || coverage.total === 0) return undefined;
  const count = countLabel(intl, noun, coverage.total);
  return coverage.oldest_at
    ? intl.formatMessage(
        { id: "connectors.data.coverage_oldest", defaultMessage: "{count} · oldest {date}" },
        { count, date: shortDay(intl, coverage.oldest_at) },
      )
    : count;
}

/**
 * The stream as a noun inside a sentence — "Fetch the newest {stream}" on the
 * refresh button, its hint and its confirm dialog.
 */
export function streamNoun(intl: IntlShape, stream: AccountDataStream): string {
  switch (stream) {
    case "posts":
      return intl.formatMessage({ id: "connectors.data.stream_noun.posts", defaultMessage: "posts" });
    case "replies":
      return intl.formatMessage({ id: "connectors.data.stream_noun.replies", defaultMessage: "replies" });
    case "received_replies":
      return intl.formatMessage({
        id: "connectors.data.stream_noun.received_replies",
        defaultMessage: "comments",
      });
  }
}

/** The Data page's tab names. */
export const DATA_TAB_LABEL: Record<"posts" | "replies" | "received_replies" | "activity", MessageDescriptor> = {
  posts: { id: "connectors.data.tab.posts", defaultMessage: "Posts" },
  replies: { id: "connectors.data.tab.replies", defaultMessage: "Your replies" },
  received_replies: { id: "connectors.data.tab.received_replies", defaultMessage: "Comments" },
  activity: { id: "connectors.data.tab.activity", defaultMessage: "Activity" },
};

/** The search field names the list it filters — the search is per tab. */
export const SEARCH_PLACEHOLDER: Record<string, MessageDescriptor> = {
  posts: { id: "connectors.data.search.posts", defaultMessage: "Search posts…" },
  replies: { id: "connectors.data.search.replies", defaultMessage: "Search your replies…" },
  received_replies: { id: "connectors.data.search.received_replies", defaultMessage: "Search comments…" },
};

/**
 * The tab the page shows for `tab`: itself when the page has it, else Posts (an
 * old `?tab=followers` or `?tab=replies` link too). The search box reads this,
 * not the raw tab.
 */
export function effectiveDataTab(tab: string, tabs: readonly string[]): string {
  return tabs.includes(tab) ? tab : "posts";
}

/**
 * The Data page's tabs (plan: Posts, Comments, Activity). The user's own
 * replies are no longer read by a refresh, so they have no tab.
 */
export const DATA_PAGE_TABS = ["posts", "received_replies", "activity"] as const;

/** The tab ids `?tab=` may name. Anything else falls back to Posts. */
export const VALID_TABS: readonly string[] = DATA_PAGE_TABS;
