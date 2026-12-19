/**
 * The one builder of a link to the posts list — the Calendar page's list mode
 * (`/calendar?view=list`): All · Drafts · Scheduled · Published · Failed, and the Archive.
 * Every link, toast, notification and in-page URL update that points at the
 * list goes through here, so the address lives in one place (it was `/drafts`
 * until the Drafts page merged into the Calendar; old `/drafts…`
 * and `/posts…` links 308 here, query kept — `front/redirects.ts`). The backend
 * twin is `back/app/utils/posts_list_url.py`.
 */

/** The list's tabs (`all` when the URL names none), the Archive among them — the calendar's
 *  status vocabulary (`components/calendar/statusFilter.ts`; an old `draft` link still opens Drafts). */
export type PostsListStatus = "all" | "drafts" | "scheduled" | "published" | "failed" | "archived";

export const POSTS_LIST_PATHNAME = "/calendar";

type ParamValue = string | null | undefined;

/**
 * `/calendar?view=list&…` with the given params (empty and null ones dropped),
 * `view=list` always first. Takes a record or the page's current
 * `URLSearchParams`, so an in-page update keeps every other param it carries.
 */
export function postsListUrl(params: URLSearchParams | Record<string, ParamValue> = {}): string {
  const out = new URLSearchParams({ view: "list" });
  const entries: Array<[string, ParamValue]> =
    params instanceof URLSearchParams ? [...params.entries()] : Object.entries(params);
  for (const [key, value] of entries) {
    if (key === "view" || value === null || value === undefined || value === "") continue;
    out.set(key, value);
  }
  return `${POSTS_LIST_PATHNAME}?${out.toString()}`;
}

/** The list opened on one post (`focus`), on its tab when the caller knows it. */
export function postsListPostUrl(postId: string, status?: PostsListStatus): string {
  return postsListUrl({ status, focus: postId });
}

/**
 * The Calendar page opened on one post in the user's own last view
 * (`/calendar?focus=<id>`, no `view`): the list focuses it on its tab, the
 * calendar on its day (`useCalendarFocus`).
 */
export function calendarPostUrl(postId: string): string {
  return `${POSTS_LIST_PATHNAME}?${new URLSearchParams({ focus: postId }).toString()}`;
}

/** True while the browser shows the posts list (the Calendar page in list mode). */
export function isOnPostsList(location: Pick<Location, "pathname" | "search"> = window.location): boolean {
  return (
    location.pathname === POSTS_LIST_PATHNAME &&
    new URLSearchParams(location.search).get("view") === "list"
  );
}

/**
 * A stored same-origin path that still names a retired list address
 * (`/drafts…`, `/posts…` — notification rows outlive renames) rewritten to the
 * list, its query kept; any other path unchanged. Saves the user the 308 hop.
 */
export function upgradeLegacyPostsListPath(path: string): string {
  const match = /^\/(?:drafts|posts)(?=$|[?#])(\?[^#]*)?(#.*)?$/.exec(path);
  if (!match) return path;
  const query = new URLSearchParams((match[1] ?? "").slice(1));
  return `${postsListUrl(query)}${match[2] ?? ""}`;
}

/**
 * Open the posts list from any page: on the Calendar page itself a native
 * `pushState` (the page switches mode from its search params, no App Router
 * transition — the way its own view controls move); elsewhere `push`, the
 * caller's `router.push`.
 */
export function openPostsList(push: (href: string) => void, href: string = postsListUrl()): void {
  if (window.location.pathname === POSTS_LIST_PATHNAME) {
    window.history.pushState(null, "", href);
    return;
  }
  push(href);
}
