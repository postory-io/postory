/** The top bar's notices chip: nothing, one notice's title, or a count — a click lists them all with their actions. */
import { setReconnectHandler } from "@/components/connectors/reconnect";
import analytics from "@/lib/analytics";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders as render, screen, userEvent, within } from "@/test/render";

import type { AttentionItem } from "./attentionItems";
import { AttentionStrip } from "./AttentionStrip";
import type { AttentionState } from "./useAttention";

const reconnect = (platform: string, handle: string): AttentionItem => ({
  id: `reconnect:${platform}`,
  key: "reconnect",
  tone: "broken",
  title: `Reconnect ${handle} to keep publishing`,
  reason: "The authorization expired.",
  actionLabel: "Reconnect",
  action: { kind: "reconnect", platform, connectionId: `${platform}1` },
  platform,
});

const overdue: AttentionItem = {
  id: "overdue_reminders",
  key: "overdue_reminders",
  tone: "waiting",
  title: "3 reminders waiting to be posted",
  reason: "Their time has passed — post them by hand or skip them.",
  actionLabel: "Review",
  action: { kind: "href", href: "/calendar?view=list&status=scheduled" },
};

function state(items: AttentionItem[], over: Partial<AttentionState> = {}): AttentionState {
  return {
    items,
    ready: true,
    failed: false,
    refresh: vi.fn(),
    resendState: "idle",
    resendError: null,
    resend: vi.fn(async () => {}),
    ...over,
  };
}

function renderStrip(attention: AttentionState) {
  return render(<AttentionStrip attention={attention} onConnected={vi.fn()} />);
}

describe("AttentionStrip", () => {
  afterEach(() => setReconnectHandler(null));

  it("shows nothing when nothing needs attention, and says it is ready", () => {
    renderStrip(state([]));
    const strip = screen.getByTestId("start-attention");
    expect(strip).toHaveAttribute("data-ready", "true");
    expect(screen.queryByTestId("start-attention-chip")).toBeNull();
  });

  it("says one notice by its title (its count below sm), and lists it with its action on click", async () => {
    renderStrip(state([reconnect("x", "@v")]));
    const chip = screen.getByTestId("start-attention-chip");
    expect(chip).toHaveTextContent("Reconnect @v to keep publishing");
    expect(chip).toHaveTextContent("1 needs attention");
    expect(screen.queryByTestId("start-attention-list")).toBeNull();

    await userEvent.click(chip);
    expect(chip).toHaveAttribute("aria-expanded", "true");
    const list = screen.getByTestId("start-attention-list");
    expect(within(list).getAllByTestId("start-attention-row")).toHaveLength(1);
    expect(within(list).getByRole("button", { name: "Reconnect" })).toBeInTheDocument();
  });

  it("counts several and opens every one as a list under the chip", async () => {
    renderStrip(state([reconnect("x", "@v"), reconnect("threads", "@t"), overdue]));
    const chip = screen.getByTestId("start-attention-chip");
    expect(chip).toHaveTextContent("3 need attention");

    await userEvent.click(chip);
    const list = screen.getByTestId("start-attention-list");
    expect(within(list).getAllByRole("listitem")).toHaveLength(3);
    expect(list).toHaveAttribute("data-topbar-panel");
    expect(list.className).toMatch(/max-h-\[min\(60dvh,420px\)\]/);

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByTestId("start-attention-list")).toBeNull();
  });

  it("tones the chip red only when something is broken", () => {
    const { unmount } = renderStrip(state([overdue]));
    expect(screen.getByTestId("start-attention-chip")).toHaveAttribute("data-tone", "waiting");
    unmount();
    renderStrip(state([overdue, reconnect("x", "@v")]));
    expect(screen.getByTestId("start-attention-chip")).toHaveAttribute("data-tone", "broken");
  });

  it("reconnects the row's own account, an Instagram one through the way it was connected", async () => {
    const handler = vi.fn();
    setReconnectHandler(handler);
    const ig = (authVariant: string): AttentionItem => ({
      ...reconnect("instagram", "@ig"),
      id: `reconnect:${authVariant}`,
      action: { kind: "reconnect", platform: "instagram", authVariant, connectionId: `ig-${authVariant}` },
    });
    const onConnected = vi.fn();
    const { unmount } = render(<AttentionStrip attention={state([ig("instagram_login")])} onConnected={onConnected} />);
    await userEvent.click(screen.getByTestId("start-attention-chip"));
    await userEvent.click(screen.getByRole("button", { name: "Reconnect" }));
    expect(handler).toHaveBeenLastCalledWith({
      tile: "instagram_standalone", connectionId: "ig-instagram_login", entryPoint: "start_attention", onConnected,
    });
    // The list went with the press: the chip holds the focus the dialog gives back.
    expect(screen.queryByTestId("start-attention-list")).toBeNull();
    expect(screen.getByTestId("start-attention-chip")).toHaveFocus();
    unmount();

    renderStrip(state([ig("facebook_login")]));
    await userEvent.click(screen.getByTestId("start-attention-chip"));
    await userEvent.click(screen.getByRole("button", { name: "Reconnect" }));
    expect(handler).toHaveBeenLastCalledWith(expect.objectContaining({ tile: "instagram", connectionId: "ig-facebook_login" }));
  });

  it("offers a retry when the read failed", async () => {
    const attention = state([], { failed: true });
    renderStrip(attention);
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(attention.refresh).toHaveBeenCalled();
  });

  it("counts a row's action as home_card_clicked on the attention list", async () => {
    const capture = vi.mocked(analytics.capture);
    capture.mockClear();
    renderStrip(state([overdue]));
    await userEvent.click(screen.getByTestId("start-attention-chip"));
    await userEvent.click(screen.getByRole("link", { name: "Review" }));
    expect(capture).toHaveBeenCalledWith("home_card_clicked", {
      card: "attention_list",
      action: "overdue_reminders",
      target: "/calendar?view=list&status=scheduled",
    });
  });

  it("closes the list when a row's link is followed", async () => {
    renderStrip(state([overdue]));
    await userEvent.click(screen.getByTestId("start-attention-chip"));
    await userEvent.click(screen.getByRole("link", { name: "Review" }));
    expect(screen.queryByTestId("start-attention-list")).toBeNull();
  });

  it("announces the resend's progress in a polite live region", () => {
    const email: AttentionItem = {
      id: "email_unverified",
      key: "email_unverified",
      tone: "waiting",
      title: "Verify your email",
      reason: "Check your inbox for the link.",
      actionLabel: "Resend",
      action: { kind: "resend" },
    };
    const { rerender } = renderStrip(state([email]));
    const status = screen.getByTestId("start-attention-resend-status");
    expect(status).toHaveAttribute("aria-live", "polite");
    rerender(<AttentionStrip attention={state([email], { resendState: "sent" })} onConnected={vi.fn()} />);
    expect(status).toHaveTextContent("Verification email sent");
  });
});
