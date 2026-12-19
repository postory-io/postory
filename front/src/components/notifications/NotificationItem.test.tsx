/**
 * The bell row's type → (icon, href) mapping.
 *
 * This is the one place a notification becomes clickable, and a gap here is
 * SILENT: an unmapped type falls through `getVariant`'s default to a generic
 * Bell and `href: null`, so the row still renders, still marks itself read, and
 * simply goes nowhere. Nothing errors, nothing logs.
 *
 * The coverage suite reads `back/contracts/notification_types.json` — the
 * generated list of every type the backend can write — so a new backend type
 * fails here on the same commit instead of quietly becoming a dead row.
 */
import { fireEvent, renderWithProviders as render, screen } from "@/test/render";
import { afterEach, describe, expect, test, vi } from "vitest";

import { mockRouter } from "@/test/setup";

import { notificationFixture, notificationTypes } from "@/test/factories/misc";
import { describeCrossStack, readBackendSource } from "@/test/support/backend";

import { NotificationItem } from "./NotificationItem";
import { EXTERNAL_URL_PLATFORMS } from "./notificationVariant";
import { hintOf } from "@/test/support/hint";

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

/** The rendered row, plus the href it navigates to (null when not a link). */
function renderRow(...args: Parameters<typeof notificationFixture>) {
  const { unmount } = render(<NotificationItem notification={notificationFixture(...args)} />);
  const row = screen.getByTestId("notification-item");
  return {
    row,
    href: row.tagName === "A" ? row.getAttribute("href") : null,
    icon: row.querySelector("svg"),
    unmount,
  };
}

// The /notifications page is where a row is read in full: an alert's action
// line ("…will fail the same way until this is fixed.") must never be cut off
// there. The bell popup stays compact; "See all" leads to the full page.
describe("NotificationItem — body and title clamping", () => {
  const body =
    "Postory could not open @acme on X (it may be suspended, deactivated or set to private). " +
    "The next scheduled run will fail the same way until this is fixed.";

  function renderVariant(variant: "compact" | "full") {
    render(
      <NotificationItem
        variant={variant}
        notification={notificationFixture("post_failed", { body })}
      />,
    );
    return {
      body: screen.getByText(body),
      title: screen.getByText("A post failed to publish"),
    };
  }

  test("full variant wraps the whole body and title", () => {
    const row = renderVariant("full");
    expect(row.body.className).not.toMatch(/line-clamp/);
    expect(row.title.className).not.toMatch(/line-clamp/);
  });

  // A clamped line's hint opens only while it is cut off.
  function clamp(el: HTMLElement) {
    Object.defineProperty(el, "scrollHeight", { configurable: true, value: 60 });
    Object.defineProperty(el, "clientHeight", { configurable: true, value: 30 });
  }

  test("compact variant keeps its clamps and shows the whole body on hover", () => {
    const row = renderVariant("compact");
    expect(row.body.className).toContain("line-clamp-2");
    expect(hintOf(row.body)).toBeNull();
    clamp(row.body);
    expect(hintOf(row.body)).toBe(body);
    expect(row.title.className).toContain("line-clamp-2");
    // Two lines at every width: a desktop one-line clamp hid the key word of longer uk titles.
    expect(row.title.className).not.toMatch(/line-clamp-1/);
    clamp(row.title);
    expect(hintOf(row.title)).toBe("A post failed to publish");
  });
});

describe("NotificationItem — post_failed deep link", () => {
  test("opens the exact post the producer stored", () => {
    const { href } = renderRow("post_failed", {
      data: { cta: "/posts?status=draft&focus=abc-123" },
    });
    expect(href).toBe("/calendar?view=list&status=draft&focus=abc-123");
  });

  test("an auth failure sends the user to reconnect instead", () => {
    expect(renderRow("post_failed", { data: { cta: "/accounts" } }).href).toBe("/accounts");
  });

  // `data` is stored JSON that ends up in an href. It may retarget the row
  // within Postory, never off-origin — so anything that isn't a plain path
  // falls back to the type's own route rather than being followed.
  test.each([
    ["an absolute URL", "https://evil.com/x"],
    ["a protocol-relative host", "//evil.com/x"],
    ["a javascript: scheme", "javascript:alert(1)"],
    ["a backslash", "/ok\\evil"],
    ["whitespace inside", "/ok evil"],
    ["no leading slash", "posts"],
    ["a non-string", 42],
  ])("%s is ignored, falling back to the posts list", (_why, cta) => {
    expect(renderRow("post_failed", { data: { cta } }).href).toBe("/calendar?view=list");
  });

  test("no stored cta at all still lands on the posts list", () => {
    expect(renderRow("post_failed", { data: null }).href).toBe("/calendar?view=list");
  });

  test("updates a same-page deep link without a router transition", () => {
    window.history.replaceState(null, "", "/calendar?view=list&status=scheduled");
    const pushState = vi.spyOn(window.history, "pushState");
    const { row } = renderRow("post_failed", {
      data: { cta: "/posts?status=draft&focus=abc-123" },
    });

    fireEvent.click(row);

    expect(pushState).toHaveBeenCalledExactlyOnceWith(
      null,
      "",
      "/calendar?view=list&status=draft&focus=abc-123",
    );
  });

  test("keeps modified same-page clicks as normal links", () => {
    window.history.replaceState(null, "", "/calendar?view=list&status=scheduled");
    const pushState = vi.spyOn(window.history, "pushState");
    const { row } = renderRow("post_failed", {
      data: { cta: "/posts?status=draft&focus=abc-123" },
    });
    // Keep jsdom from attempting a real tab navigation after this unit-level
    // modifier assertion; the component must still leave the href untouched.
    row.addEventListener("click", (event) => event.preventDefault(), { once: true });

    fireEvent.click(row, { metaKey: true });

    expect(pushState).not.toHaveBeenCalled();
  });
});

describe("NotificationItem — post_failed second path to the post", () => {
  // An auth failure's own CTA is /accounts, so without a second link the row
  // never leads back to the post that failed — reconnecting was the only thing
  // the alert offered, and the failed delivery stayed unfindable.
  test("offers Open post when the row itself goes to /accounts", () => {
    render(
      <NotificationItem
        notification={notificationFixture("post_failed", {
          data: { cta: "/accounts", post_id: "abc-123" },
        })}
      />,
    );

    // No `status=`: the posts page resolves the tab from the id, the way the
    // producer's own `_post_cta_path` does. A baked-in tab flashed an empty
    // Scheduled list for a draft/archived post.
    expect(screen.getByTestId("notification-secondary-cta")).toHaveAttribute(
      "data-href",
      "/calendar?view=list&focus=abc-123",
    );
  });

  test("prefers the producer's own secondary_cta over the derived one", () => {
    render(
      <NotificationItem
        notification={notificationFixture("post_failed", {
          data: {
            cta: "/accounts",
            post_id: "abc-123",
            secondary_cta: "/drafts?status=archived&focus=abc-123",
          },
        })}
      />,
    );

    expect(screen.getByTestId("notification-secondary-cta")).toHaveAttribute(
      "data-href",
      "/calendar?view=list&status=archived&focus=abc-123",
    );
  });

  test("does not repeat the row's own destination as a second link", () => {
    render(
      <NotificationItem
        notification={notificationFixture("post_failed", {
          data: { cta: "/calendar?view=list&focus=abc-123", post_id: "abc-123" },
        })}
      />,
    );

    expect(screen.queryByTestId("notification-secondary-cta")).toBeNull();
  });

  test("an off-origin secondary_cta is ignored like any other stored path", () => {
    render(
      <NotificationItem
        notification={notificationFixture("post_failed", {
          data: { cta: "/accounts", secondary_cta: "https://evil.com/x" },
        })}
      />,
    );

    expect(screen.queryByTestId("notification-secondary-cta")).toBeNull();
  });

  test("the second link navigates without following the row's own href", () => {
    window.history.replaceState(null, "", "/settings");
    const { getByTestId } = render(
      <NotificationItem
        notification={notificationFixture("post_failed", {
          data: { cta: "/accounts", post_id: "abc-123" },
        })}
      />,
    );

    fireEvent.click(getByTestId("notification-secondary-cta"));

    expect(mockRouter.push).toHaveBeenCalledWith("/calendar?view=list&focus=abc-123");
  });

  test("a same-page second link updates the query without a router transition", () => {
    window.history.replaceState(null, "", "/calendar?view=list&status=archived");
    const pushState = vi.spyOn(window.history, "pushState");
    const { getByTestId } = render(
      <NotificationItem
        notification={notificationFixture("post_failed", {
          data: { cta: "/accounts", post_id: "abc-123" },
        })}
      />,
    );

    fireEvent.click(getByTestId("notification-secondary-cta"));

    expect(pushState).toHaveBeenCalledExactlyOnceWith(
      null,
      "",
      "/calendar?view=list&focus=abc-123",
    );
    expect(mockRouter.push).not.toHaveBeenCalled();
  });
});

describe("NotificationItem — AI-app publish rows", () => {
  // Every MCP publish writes one of these. The row is the user's evidence that
  // an app posted in their name, so it has to lead to the post — and the tweet
  // itself is off-origin, which is why it is a validated second link and never
  // the row's own href.
  const permalink = "https://x.com/jane/status/1234567890";

  test("the row goes to the post inside Postory, not to X", () => {
    expect(
      renderRow("mcp_publish", {
        data: { cta: "/calendar?view=list&focus=abc-123", external_url: permalink },
      }).href,
    ).toBe("/calendar?view=list&focus=abc-123");
  });

  test("uses the bot icon, not the generic bell", () => {
    const { icon } = renderRow("mcp_publish", { data: { cta: "/calendar?view=list" } });
    expect(icon?.getAttribute("class")).toContain("lucide-bot");
  });

  test("falls back to the posts list when the producer stored no path", () => {
    expect(renderRow("mcp_publish", { data: null }).href).toBe("/calendar?view=list");
  });

  test("offers the X permalink as a second, external link", () => {
    render(
      <NotificationItem
        notification={notificationFixture("mcp_publish", {
          data: { cta: "/calendar?view=list&focus=abc-123", external_url: permalink },
        })}
      />,
    );

    const cta = screen.getByTestId("notification-secondary-cta");
    expect(cta).toHaveAttribute("data-href", permalink);
    expect(cta).toHaveAttribute("data-external", "true");
  });

  test("opens the permalink in a new tab without handing over the opener", () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    const { getByTestId } = render(
      <NotificationItem
        notification={notificationFixture("mcp_publish", {
          data: { cta: "/calendar?view=list&focus=abc-123", external_url: permalink },
        })}
      />,
    );

    fireEvent.click(getByTestId("notification-secondary-cta"));

    expect(open).toHaveBeenCalledWith(permalink, "_blank", "noopener,noreferrer");
    expect(mockRouter.push).not.toHaveBeenCalled();
  });

  // `data` is stored JSON that ends up in a link the user taps. A row that was
  // written wrong, or tampered with, must offer no link at all.
  test.each([
    ["http, not https", "http://x.com/jane/status/1"],
    ["a hostile scheme", "javascript:alert(1)"],
    ["a data URL", "data:text/html,<script>x</script>"],
    ["protocol-relative", "//x.com/jane/status/1"],
    ["a host that merely ends in x.com", "https://notx.com/jane/status/1"],
    ["x.com as a label, not the host", "https://x.com.evil.tld/jane/status/1"],
    ["x.com in the userinfo", "https://x.com@evil.tld/status/1"],
    ["X only in the query", "https://evil.tld/?u=https://x.com/jane"],
    ["not a string", 12345],
    ["a Threads link over http", "http://www.threads.com/@jane/post/C1"],
    ["threads.com as a label, not the host", "https://threads.com.evil.io/@jane/post/C1"],
    ["a host that merely ends in threads.net", "https://evilthreads.net/@jane/post/C1"],
    ["an unlisted Threads subdomain", "https://m.threads.com/@jane/post/C1"],
    ["bsky.app as a label, not the host", "https://bsky.app.evil.io/profile/j/post/3k"],
    ["a bsky.app subdomain", "https://staging.bsky.app/profile/j/post/3k"],
    ["Bluesky's PDS, not the app", "https://bsky.social/profile/j/post/3k"],
    ["threads.com in the userinfo", "https://threads.com@evil.tld/@jane/post/C1"],
    ["an object key, not a host", "https://constructor/x"],
  ])("ignores an external_url that is %s", (_label, value) => {
    render(
      <NotificationItem
        notification={notificationFixture("mcp_publish", {
          data: { cta: "/calendar?view=list&focus=abc-123", external_url: value },
        })}
      />,
    );

    expect(screen.queryByTestId("notification-secondary-cta")).toBeNull();
  });
});

describe("NotificationItem — the sent post's platform names the link", () => {
  // A reply an AI app sent on Threads or Bluesky is as much the user's evidence
  // as a tweet: the row offers it the same way, named for its platform.
  test.each([
    ["https://x.com/jane/status/1234567890", "View on X"],
    ["https://www.threads.com/@jane/post/DQx1AbC", "View on Threads"],
    ["https://threads.com/@jane/post/DQx1AbC", "View on Threads"],
    ["https://www.threads.net/@jane/post/DQx1AbC", "View on Threads"],
    ["https://threads.net/@jane/post/DQx1AbC", "View on Threads"],
    ["https://bsky.app/profile/jane.bsky.social/post/3m5abcxyz", "View on Bluesky"],
  ])("%s → %s", (url, label) => {
    render(
      <NotificationItem
        notification={notificationFixture("mcp_publish", {
          data: { cta: "/calendar?view=list&focus=abc-123", external_url: url },
        })}
      />,
    );

    const cta = screen.getByTestId("notification-secondary-cta");
    expect(cta).toHaveAttribute("data-href", url);
    expect(cta).toHaveAttribute("data-external", "true");
    expect(cta).toHaveTextContent(label);
  });
});

describeCrossStack("the bell's permalink hosts mirror the backend's", () => {
  // Three copies of one host map on purpose (each is the last check before a
  // tap); this holds the web copy to the producer's. The backend test
  // `test_external_url_host_maps_mirror` holds the Telegram copy to it.
  test("notify.PERMALINK_PLATFORMS == EXTERNAL_URL_PLATFORMS", () => {
    const source = readBackendSource("app/services/publish/notify.py");
    const block = source.match(/PERMALINK_PLATFORMS: dict\[str, str\] = \{([^}]*)\}/);
    expect(block).not.toBeNull();
    const backend = Object.fromEntries(
      [...block![1].matchAll(/"([^"]+)":\s*"([^"]+)"/g)].map((m) => [m[1], m[2]]),
    );
    expect(Object.keys(backend).length).toBeGreaterThanOrEqual(9);
    expect(backend).toEqual({ ...EXTERNAL_URL_PLATFORMS });
  });
});

describe("NotificationItem — mcp_schedule_skipped", () => {
  test("lands on the calendar, where the queued delivery was", () => {
    expect(renderRow("mcp_schedule_skipped", { data: null }).href).toBe("/calendar");
  });

  test("follows the producer's own deep link to the post", () => {
    expect(
      renderRow("mcp_schedule_skipped", { data: { cta: "/calendar?view=list&focus=abc-123" } }).href,
    ).toBe("/calendar?view=list&focus=abc-123");
  });

  test("never offers an external link — nothing was published", () => {
    render(
      <NotificationItem
        notification={notificationFixture("mcp_schedule_skipped", {
          data: { cta: "/calendar?view=list", external_url: "https://x.com/jane/status/1" },
        })}
      />,
    );

    expect(screen.queryByTestId("notification-secondary-cta")).toBeNull();
  });
});

describe("NotificationItem — mcp_approval_pending", () => {
  // The producer stores the approval screen for this exact proposal; the row is
  // useless without it, and the proposal is gone in ten minutes.
  test("opens the approval screen the producer stored", () => {
    expect(
      renderRow("mcp_approval_pending", {
        data: { cta: "/ai-apps/approve?proposal=abc" },
      }).href,
    ).toBe("/ai-apps/approve?proposal=abc");
  });

  test("falls back to the AI apps page, which lists what is still waiting", () => {
    expect(renderRow("mcp_approval_pending", { data: null }).href).toBe("/settings/ai-apps");
  });

  test("uses the bot icon like the rest of the MCP family", () => {
    const { icon } = renderRow("mcp_approval_pending", { data: null });
    expect(icon?.getAttribute("class")).toContain("lucide-bot");
  });
});

describe("NotificationItem — scheduled_reminder", () => {
  // The nudge used to open a bare /calendar, i.e. whatever view the user last
  // used — almost never the day the reminder went overdue on.
  test("follows the day the producer stored", () => {
    expect(
      renderRow("scheduled_reminder", { data: { cta: "/calendar?date=2026-08-29" } }).href,
    ).toBe("/calendar?date=2026-08-29");
  });

  test("falls back to the calendar when nothing was stored", () => {
    expect(renderRow("scheduled_reminder", { data: null }).href).toBe("/calendar");
  });
});

// `back/` is not mounted in the `front` container, so this reports as skipped
// there and really runs on the host / CI — the same honesty rule as the other
// FE/BE parity suites. `notificationTypes()` returns [] rather than throwing,
// because a skipped suite's body is still collected.
describeCrossStack("every backend notification type is clickable", () => {
  const types = notificationTypes();


  test.each(types)("%s renders a row that navigates somewhere", (type) => {
    const { row, href } = renderRow(type);
    expect(row.tagName).toBe("A");
    expect(href).toMatch(/^\/[a-z]/);
  });
});
