/** Home on a server of one's own: the owner with no AI yet is shown the three ways to get one, and no one else is. */
import { beforeEach, expect, it, vi } from "vitest";

import { readCloudLink, type CloudLink } from "@/services/cloudLink";
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render";

import { AiSourceCard } from "./AiSourceCard";

const auth = vi.hoisted(() => ({ user: { id: "u1", is_email_verified: true, local_subscriptions: {} as Record<string, boolean> } }));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: auth.user, isLoading: false, refreshUser: async () => {} }) }));
vi.mock("@/services/cloudLink", () => ({ readCloudLink: vi.fn() }));
const edition = vi.hoisted(() => ({ OWN_AI_KEYS: true }));
vi.mock("@/edition/aiKeys", () => edition);

const link = (over: Partial<CloudLink> = {}): CloudLink => ({
  linked: false, url: "https://cloud.example.com", from_env: false, account: null, accounts: [], use_ai: true,
  ai_choice: true, own_ai_key: false, sync_content: true, linked_at: null, synced_at: null, error: null, error_at: null,
  refused_count: 0, refused: [], ...over,
});

beforeEach(() => {
  window.localStorage.clear();
  edition.OWN_AI_KEYS = true;
  auth.user.local_subscriptions = {};
  auth.user.is_email_verified = true;
  vi.mocked(readCloudLink).mockReset().mockResolvedValue(link());
});

it("offers the owner with no AI the cloud, a subscription and a key, and hides when dismissed", async () => {
  const user = userEvent.setup();
  renderWithProviders(<AiSourceCard />);
  expect(await screen.findByTestId("ai-source-card")).toBeInTheDocument();
  expect(screen.getByTestId("ai-source-cloud-link")).toHaveAttribute("href", expect.stringContaining("/settings/cloud"));
  expect(screen.getByTestId("ai-source-subscription-link")).toHaveAttribute("href", expect.stringContaining("/settings/general#local-ai"));
  expect(screen.getByTestId("ai-source-key")).toHaveTextContent("OPENROUTER_API_KEY=");
  await user.click(screen.getByRole("button", { name: "Hide" }));
  expect(screen.queryByTestId("ai-source-card")).not.toBeInTheDocument();
  expect(window.localStorage.getItem("postory.ai-source.dismissed")).toBe("1");
});

it.each([
  ["the server has its own key", link({ own_ai_key: true }), {}],
  ["the cloud runs its AI", link({ linked: true, use_ai: true }), {}],
  ["a subscription is on", link(), { ollama: true }],
  ["the reader is not the owner", link({ ai_choice: false }), {}],
])("shows nothing when %s", async (_why, read, subscriptions) => {
  auth.user.local_subscriptions = subscriptions as Record<string, boolean>;
  vi.mocked(readCloudLink).mockResolvedValue(read);
  renderWithProviders(<AiSourceCard />);
  await waitFor(() => expect(readCloudLink).toHaveBeenCalled());
  await Promise.resolve();
  expect(screen.queryByTestId("ai-source-card")).not.toBeInTheDocument();
});

it("never shows on Postory Cloud, whose AI is ours", async () => {
  edition.OWN_AI_KEYS = false;
  renderWithProviders(<AiSourceCard />);
  await Promise.resolve();
  expect(readCloudLink).not.toHaveBeenCalled();
  expect(screen.queryByTestId("ai-source-card")).not.toBeInTheDocument();
});

it("asks nothing before the email is confirmed, which the link refuses", async () => {
  auth.user.is_email_verified = false;
  renderWithProviders(<AiSourceCard />);
  await Promise.resolve();
  expect(readCloudLink).not.toHaveBeenCalled();
  expect(screen.queryByTestId("ai-source-card")).not.toBeInTheDocument();
});
