/** Settings → Postory Cloud: linking with a key, what stops it in plain words, and what the linked page says. */
import { beforeEach, expect, it, vi } from "vitest";

import { ApiError } from "@/services/api";
import { changeCloudLink, endCloudLink, makeCloudLink, readCloudLink, type CloudLink } from "@/services/cloudLink";
import { renderWithProviders, screen, userEvent } from "@/test/render";

import { CloudLinkPanel } from "./CloudLinkPanel";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());
vi.mock("@/services/cloudLink", () => ({
  readCloudLink: vi.fn(), makeCloudLink: vi.fn(), changeCloudLink: vi.fn(), syncCloudLink: vi.fn(), endCloudLink: vi.fn(),
}));

const link = (over: Partial<CloudLink> = {}): CloudLink => ({
  linked: true, url: "https://cloud.example.com", from_env: false,
  account: { email: "me@example.com", name: "Me", access: "full", plan: "pro", credits: 120, ai: { text: true, media: true }, networks: ["threads"] },
  accounts: [{ id: "a1", platform: "threads", username: "me", name: null, problem: null }],
  use_ai: true, ai_choice: true, own_ai_key: false, sync_content: true, linked_at: new Date().toISOString(),
  synced_at: new Date().toISOString(), error: null, error_at: null, refused_count: 0, refused: [], ...over,
});
const UNLINKED = link({ linked: false, account: null, accounts: [], linked_at: null, synced_at: null });

beforeEach(() => { vi.mocked(readCloudLink).mockReset().mockResolvedValue(link()); });

it("says why a key was not accepted, then links with a good one", async () => {
  vi.mocked(readCloudLink).mockResolvedValue(UNLINKED);
  vi.mocked(makeCloudLink)
    .mockRejectedValueOnce(new ApiError(409, { code: "cloud_key_refused", message: "no" }))
    .mockResolvedValueOnce(link());
  const user = userEvent.setup();
  renderWithProviders(<CloudLinkPanel />);

  await user.type(await screen.findByTestId("cloud-key"), "pst_abcdefghijkl_x");
  await user.click(screen.getByTestId("cloud-link-submit"));
  expect(await screen.findByRole("alert")).toHaveTextContent("does not accept this key");
  await user.click(screen.getByTestId("cloud-link-submit"));
  expect(await screen.findByTestId("cloud-link")).toHaveTextContent("me@example.com");
});

it("shows the channels, what is not in step, and turns the AI off", async () => {
  vi.mocked(readCloudLink).mockResolvedValue(link({
    error: "cloud_unreachable", refused_count: 1,
    refused: [{ kind: "post", id: "p1", title: "My post", code: "sync_id_taken", message: "Another record already has this id." }],
  }));
  vi.mocked(changeCloudLink).mockResolvedValue(link({ use_ai: false }));
  renderWithProviders(<CloudLinkPanel />);

  expect(await screen.findByText("@me")).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("can’t be reached");
  expect(screen.getByTestId("cloud-refused")).toHaveTextContent("My post");
  await userEvent.setup().click(screen.getByRole("switch", { name: "Use AI from Postory Cloud" }));
  expect(changeCloudLink).toHaveBeenCalledWith({ use_ai: false });
});

it("unlinks after a confirm; a link set on the server has no such button", async () => {
  vi.mocked(endCloudLink).mockResolvedValue();
  const user = userEvent.setup();
  const view = renderWithProviders(<CloudLinkPanel />);
  await user.click(await screen.findByTestId("cloud-unlink"));
  vi.mocked(readCloudLink).mockResolvedValue(UNLINKED);
  await user.click(screen.getByRole("button", { name: "Unlink" }));
  expect(endCloudLink).toHaveBeenCalled();
  expect(await screen.findByTestId("cloud-link-form")).toBeInTheDocument();
  view.unmount();

  vi.mocked(readCloudLink).mockResolvedValue(link({ from_env: true, ai_choice: false }));
  renderWithProviders(<CloudLinkPanel />);
  expect(await screen.findByTestId("cloud-link")).toHaveTextContent("POSTORY_CLOUD_KEY");
  expect(screen.queryByTestId("cloud-unlink")).toBeNull();
  expect(screen.queryByRole("switch", { name: "Use AI from Postory Cloud" })).toBeNull();
});

it("never promises a retry it will not make, and names a key that stops the link", async () => {
  vi.mocked(readCloudLink).mockResolvedValue(UNLINKED);
  vi.mocked(makeCloudLink)
    .mockRejectedValueOnce(new ApiError(502, { code: "cloud_unreachable", message: "no" }))
    .mockRejectedValueOnce(new ApiError(422, { code: "copy_key_required", message: "no" }));
  const user = userEvent.setup();
  const view = renderWithProviders(<CloudLinkPanel />);
  await user.type(await screen.findByTestId("cloud-key"), "pst_abcdefghijkl_x");
  await user.click(screen.getByTestId("cloud-link-submit"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Try again in a moment");
  await user.click(screen.getByTestId("cloud-link-submit"));
  expect(await screen.findByRole("alert")).toHaveTextContent("This key is for apps");
  view.unmount();

  vi.mocked(readCloudLink).mockResolvedValue(link({ error: "app_paused" }));
  renderWithProviders(<CloudLinkPanel />);
  expect(await screen.findByRole("status")).toHaveTextContent("paused on Postory Cloud");
});

it("has no form while POSTORY_CLOUD_KEY sets the link, and names it when the server refuses one", async () => {
  vi.mocked(readCloudLink).mockResolvedValue({ ...UNLINKED, key_in_settings: true });
  const view = renderWithProviders(<CloudLinkPanel />);
  expect(await screen.findByTestId("cloud-link-key-in-settings")).toHaveTextContent("POSTORY_CLOUD_KEY");
  expect(screen.queryByTestId("cloud-link-form")).toBeNull();
  view.unmount();

  vi.mocked(readCloudLink).mockResolvedValue(UNLINKED);
  vi.mocked(makeCloudLink).mockRejectedValueOnce(new ApiError(409, { code: "cloud_link_from_settings", message: "no" }));
  const user = userEvent.setup();
  renderWithProviders(<CloudLinkPanel />);
  await user.type(await screen.findByTestId("cloud-key"), "pst_abcdefghijkl_x");
  await user.click(screen.getByTestId("cloud-link-submit"));
  expect(await screen.findByRole("alert")).toHaveTextContent("set by POSTORY_CLOUD_KEY");
});

it("takes a new key where the old one stopped, without unlinking", async () => {
  vi.mocked(readCloudLink).mockResolvedValue(link({ error: "cloud_key_refused" }));
  vi.mocked(makeCloudLink).mockReset().mockResolvedValue(link());
  const user = userEvent.setup();
  const view = renderWithProviders(<CloudLinkPanel />);
  await user.type(await screen.findByTestId("cloud-key"), "pst_abcdefghijkl_x");
  await user.click(screen.getByTestId("cloud-link-submit"));
  expect(makeCloudLink).toHaveBeenCalledWith("pst_abcdefghijkl_x");
  await vi.waitFor(() => expect(screen.queryByTestId("cloud-link-form")).toBeNull());
  view.unmount();

  vi.mocked(readCloudLink).mockResolvedValue(link({ error: "cloud_key_refused", from_env: true }));
  renderWithProviders(<CloudLinkPanel />);
  await screen.findByTestId("cloud-link");
  expect(screen.queryByTestId("cloud-link-form")).toBeNull();
});

it("says it is in step only once everything is over, and promises nothing with sync off", async () => {
  const status = async (over: Partial<CloudLink>) => {
    vi.mocked(readCloudLink).mockResolvedValue(link(over));
    const view = renderWithProviders(<CloudLinkPanel />);
    const said = (await screen.findByRole("status")).textContent;
    view.unmount();
    return said;
  };
  expect(await status({})).toContain("In step");
  expect(await status({ catching_up: true })).toContain("Bringing your posts and media over");
  expect(await status({ synced_at: null })).toContain("Bringing your posts and media over");
  expect(await status({ synced_at: null, sync_content: false })).toBe("Linked to Postory Cloud");
});
