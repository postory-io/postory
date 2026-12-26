/**
 * The empty-chat note after a first message never ran. After the credit wall
 * a 0-credit owner must get a next step (Buy credits), not only "send it
 * again", which just hits the wall again.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders, screen, userEvent } from "@/test/render";

import { UnsentMessageNotice } from "./UnsentMessageNotice";

const openBuyCredits = vi.fn();
vi.mock("@/components/billing/BillingLimitProvider", async () =>
  (await import("@/test/fakes/billing")).billingProviderMock(() => ({ openBuyCredits })));

const capturePaywallViewed = vi.fn();
vi.mock("@/components/billing/usePaywallViewed", async (orig) => {
  const actual = await orig<typeof import("@/components/billing/usePaywallViewed")>();
  return {
    ...actual,
    usePaywallViewed: (gate: unknown) => {
      if (gate) capturePaywallViewed(gate);
    },
  };
});

let creditBalance: number | "unlimited" | null = 0;
vi.mock("@/contexts/CalendarGateContext", () => ({
  useOptionalCalendarGate: () => ({ creditBalance }),
}));

/** Null: the plans can't be read; undefined: still loading. */
let chatPrice: number | null | undefined = 5;
vi.mock("@/hooks/useCreditCosts", () => ({
  useCreditCosts: (enabled: boolean) =>
    enabled && typeof chatPrice === "number" ? { chat: chatPrice, chat_models: [{ slug: "chatgpt", name: "ChatGPT", message: 39, post: 6 }] } : enabled ? chatPrice : undefined,
}));

beforeEach(() => {
  chatPrice = 5;
  openBuyCredits.mockReset();
  capturePaywallViewed.mockReset();
  creditBalance = 0;
});

describe("UnsentMessageNotice", () => {
  it("a zero-price retry never offers a credit purchase at a negative balance", () => {
    creditBalance = -5;
    chatPrice = 0;
    renderWithProviders(<UnsentMessageNotice message="Try again" reason="plan_limit" isReadOnly={false} />);
    expect(screen.queryByTestId("chat-unsent-buy-credits")).not.toBeInTheDocument();
  });

  it("offers Buy credits after the credit wall while the balance is empty, and opens the picker", async () => {
    renderWithProviders(
      <UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly={false} />,
    );

    expect(screen.getByText(/you didn't have enough credits\. Once you do, send it again/)).toBeInTheDocument();
    await userEvent.click(screen.getByTestId("chat-unsent-buy-credits"));
    expect(openBuyCredits).toHaveBeenCalledTimes(1);
    expect(capturePaywallViewed).toHaveBeenCalledWith(
      expect.objectContaining({ product: "chat", balance_credits: 0 }),
    );
  });

  // 1–4 credits can't pay a message; "send it again" alone hit the wall again.
  it("offers Buy credits while the balance is under a message's price, sized to the gap", async () => {
    creditBalance = 3;
    const { rerender } = renderWithProviders(
      <UnsentMessageNotice later message="Write a post" reason="plan_limit" isReadOnly={false} />,
    );
    await userEvent.click(screen.getByTestId("chat-unsent-buy-credits"));
    expect(openBuyCredits).toHaveBeenCalledWith(expect.objectContaining({ neededCredits: 2 }));
    expect(capturePaywallViewed).toHaveBeenCalledWith(
      expect.objectContaining({ cost_credits: 5, balance_credits: 3 }),
    );

    // The price is the live one, never a number of its own.
    chatPrice = 3;
    rerender(<UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly={false} />);
    expect(screen.queryByTestId("chat-unsent-buy-credits")).not.toBeInTheDocument();
  });

  it("sizes the gap to the chat's own model", async () => {
    creditBalance = 20;
    renderWithProviders(<UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly={false} model="chatgpt" />);
    await userEvent.click(screen.getByTestId("chat-unsent-buy-credits"));
    expect(openBuyCredits).toHaveBeenCalledWith(expect.objectContaining({ neededCredits: 19 }));
  });

  // With GET /api/plans down, 3 credits read as enough and "send it again" was refused again.
  it("keeps the offer while the price can't be read, with one view event, and words it neutrally while it loads", async () => {
    creditBalance = 3;
    chatPrice = undefined;
    const note = <UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly={false} />;
    const { rerender } = renderWithProviders(note);
    expect(screen.getByTestId("chat-unsent-buy-credits")).toBeInTheDocument();
    expect(screen.getByText("Your message wasn't sent:")).toBeInTheDocument();
    expect(capturePaywallViewed).not.toHaveBeenCalled();

    chatPrice = null;
    rerender(<UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly={false} />);
    expect(screen.getByText(/you didn't have enough credits\. Once you do, send it again/)).toBeInTheDocument();
    expect(capturePaywallViewed).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ cost_credits: null, balance_credits: 3 }),
    );
    await userEvent.click(screen.getByTestId("chat-unsent-buy-credits"));
    expect(openBuyCredits).toHaveBeenCalledWith(expect.objectContaining({ neededCredits: undefined }));

    creditBalance = "unlimited";
    rerender(<UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly={false} />);
    expect(screen.queryByTestId("chat-unsent-buy-credits")).not.toBeInTheDocument();
  });

  it("offers at 0 credits at once; its view event waits for the price", () => {
    chatPrice = undefined;
    const { rerender } = renderWithProviders(
      <UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly={false} />,
    );
    expect(screen.getByTestId("chat-unsent-buy-credits")).toBeInTheDocument();
    expect(capturePaywallViewed).not.toHaveBeenCalled();

    chatPrice = 5;
    rerender(<UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly={false} />);
    expect(capturePaywallViewed).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ cost_credits: 5, balance_credits: 0 }),
    );
  });

  it("keeps the offer while the balance is unknown, without a view event", () => {
    creditBalance = null;
    renderWithProviders(
      <UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly={false} />,
    );

    expect(screen.getByTestId("chat-unsent-buy-credits")).toBeInTheDocument();
    expect(capturePaywallViewed).not.toHaveBeenCalled();
  });

  it("drops the offer once the balance can pay a turn", () => {
    creditBalance = 120;
    renderWithProviders(
      <UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly={false} />,
    );

    expect(screen.queryByTestId("chat-unsent-buy-credits")).not.toBeInTheDocument();
    expect(screen.getByText("Your first message wasn't sent. Send it again:")).toBeInTheDocument();
  });

  it("has no offer for a message that simply never ran", () => {
    renderWithProviders(<UnsentMessageNotice message="Write a post" isReadOnly={false} />);

    expect(screen.queryByTestId("chat-unsent-buy-credits")).not.toBeInTheDocument();
    expect(screen.getByText("Your first message wasn't sent. Send it again:")).toBeInTheDocument();
  });

  it("has no offer in a read-only view of another user's chat", () => {
    renderWithProviders(
      <UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly />,
    );

    expect(screen.queryByTestId("chat-unsent-buy-credits")).not.toBeInTheDocument();
    expect(screen.queryByTestId("chat-unsent-use-message")).not.toBeInTheDocument();
    expect(capturePaywallViewed).not.toHaveBeenCalled();
  });


  // The unsent words go back in the composer with one click.
  it("puts the unsent message in the message box", async () => {
    const onUseMessage = vi.fn();
    renderWithProviders(
      <UnsentMessageNotice message="Write a post" reason="plan_limit" isReadOnly={false} onUseMessage={onUseMessage} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Put it in the message box" }));
    expect(onUseMessage).toHaveBeenCalledTimes(1);
  });

  // A source shared from Chrome rides with the unsent words.
  it("shows the shared source under the words", () => {
    renderWithProviders(
      <UnsentMessageNotice
        message="Write a post"
        reason="plan_limit"
        isReadOnly={false}
        source={{ kind: "selection", url: "https://en.wikipedia.org/wiki/Tea", title: "Tea", text: "Tea is a drink." }}
      />,
    );
    expect(screen.getByTestId("shared-source-quote")).toHaveTextContent("Tea is a drink.");
  });
});
