import { beforeEach, expect, test, vi } from "vitest";
import { renderWithProviders, screen, userEvent, waitFor, within } from "@/test/render";
import ReviewPage from "./page";

const api = vi.hoisted(() => vi.fn());
const context = vi.hoisted(() => ({ params: "", available: true }));
vi.mock("@/contexts/NetworksContext", () => ({
  useNetworks: () => ({networks: context.available ? [{platform: "tiktok"}] : []}),
}));
vi.mock("@/services/api", async (orig) => ({
  ...await orig<typeof import("@/services/api")>(), apiRequest: api,
}));
// The shell's top bar is not mounted here: its back link, as the page declares it.
vi.mock("@/components/layout/topbar/AppTopBar", () => ({
  AppTopBar: ({back}: {back?: {href: string; label: string}}) =>
    back ? <nav aria-label="Top bar"><a href={back.href}>{back.label}</a></nav> : null,
}));
vi.mock("next/navigation", async (orig) => ({
  ...await orig<typeof import("next/navigation")>(), useSearchParams: () => new URLSearchParams(context.params),
}));

const creator = {creator_username: "artist", creator_nickname: "Artist", creator_avatar_url: "/avatar.jpg",
  privacy_level_options: ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "SELF_ONLY"],
  max_video_post_duration_sec: 60, comment_disabled: false, duet_disabled: true, stitch_disabled: false};
const videoPreview = (over: Record<string, unknown> = {}) => ({
  version: "digest", previous_delivery: null, caption: "hello", scopes: ["video.publish", "video.upload"], account: "artist",
  media: [{id: "file", url: "/demo.mp4", name: "demo.mp4", type: "video", duration: 25}], creator, ...over,
});

beforeEach(() => {
  context.params = "post=draft&account=creator";
  context.available = true;
  api.mockReset().mockResolvedValueOnce(videoPreview()).mockResolvedValue({});
});

async function choose(u: ReturnType<typeof userEvent.setup>, name: string | RegExp, option: string) {
  await u.click(screen.getByRole("combobox", {name}));
  await u.click(screen.getByRole("option", {name: option}));
}

test("the creator picks who can view, with nothing preselected, and posting is the consent", async () => {
  renderWithProviders(<ReviewPage />);
  const submit = await screen.findByRole("button", {name: "Post to TikTok"});
  expect(api).toHaveBeenCalledWith("/api/posts/draft/tiktok/creator/preview");
  expect(screen.getByText("Artist")).toBeInTheDocument();
  expect(screen.getByText("@artist")).toBeInTheDocument();
  expect(screen.getByRole("combobox", {name: "Who can view this video"})).toHaveTextContent("Select who can view");
  expect(screen.getByRole("checkbox", {name: "Duet"})).toBeDisabled();
  expect(screen.getByText("Turned off in your TikTok settings.")).toBeInTheDocument();
  for (const name of ["Comment", "Duet", "Stitch"]) expect(screen.getByRole("checkbox", {name})).not.toBeChecked();
  expect(screen.getByRole("switch", {name: "Disclose post content"})).not.toBeChecked();
  expect(screen.queryByRole("checkbox", {name: /I confirm|agree/})).not.toBeInTheDocument();
  expect(screen.getByText(/By posting, you agree to TikTok's/)).toHaveTextContent(
    "By posting, you agree to TikTok's Music Usage Confirmation.");
  expect(screen.getByRole("link", {name: "Music Usage Confirmation"})).toHaveAttribute("target", "_blank");
  expect(submit).toBeDisabled();
  const u = userEvent.setup();
  await choose(u, "Who can view this video", "Only me");
  expect(submit).toBeEnabled();
  await u.type(screen.getByRole("textbox", {name: "Caption"}), " there");
  expect(screen.getByText("11/2200")).toBeInTheDocument();
  await u.click(submit);
  expect(await screen.findByRole("status")).toHaveTextContent("Your post is on its way to TikTok");
  // The top bar and the card both lead back to the calendar; nothing is left to edit.
  const back = screen.getAllByRole("link", {name: "Back to calendar"});
  expect(back).toHaveLength(2);
  for (const link of back) expect(link).toHaveAttribute("href", "/calendar");
  expect(within(screen.getByRole("navigation", {name: "Top bar"})).queryByText("Back to editing")).not.toBeInTheDocument();
  expect(api).toHaveBeenCalledWith("/api/posts/draft/tiktok/creator/confirm", {
    method: "POST", body: expect.objectContaining({caption: "hello there", music_consent: true, version: "digest",
      scheduled_at: null, media_ids: ["file"], options: expect.objectContaining({privacy_level: "SELF_ONLY",
        allow_duet: false, allow_comment: false, brand_content_toggle: false, brand_organic_toggle: false})}),
  });
});

test("commercial disclosure follows TikTok's labels, declarations and audience rule", async () => {
  renderWithProviders(<ReviewPage />);
  const submit = await screen.findByRole("button", {name: "Post to TikTok"});
  const u = userEvent.setup();
  await choose(u, "Who can view this video", "Everyone");
  await u.click(screen.getByRole("switch", {name: "Disclose post content"}));
  expect(submit).toBeDisabled();
  expect(screen.getAllByText("You need to indicate if your content promotes yourself, a third party, or both.").length)
    .toBeGreaterThan(0);
  await u.click(screen.getByRole("checkbox", {name: "Your brand"}));
  expect(screen.getByText("Your video will be labeled as 'Promotional content'")).toBeInTheDocument();
  expect(screen.queryByRole("link", {name: "Branded Content Policy"})).not.toBeInTheDocument();
  expect(submit).toBeEnabled();
  await u.click(screen.getByRole("checkbox", {name: "Branded content"}));
  expect(screen.getByText("Your video will be labeled as 'Paid partnership'")).toBeInTheDocument();
  expect(screen.getByText(/By posting, you agree to TikTok's/)).toHaveTextContent(
    "By posting, you agree to TikTok's Branded Content Policy and Music Usage Confirmation.");
  expect(screen.getByRole("link", {name: "Branded Content Policy"}))
    .toHaveAttribute("href", "https://www.tiktok.com/legal/page/global/bc-policy/en");
  expect(screen.getByText("Branded content visibility cannot be set to private.")).toBeInTheDocument();
  await u.click(screen.getByRole("combobox", {name: "Who can view this video"}));
  expect(screen.getByRole("option", {name: "Only me"})).toHaveAttribute("aria-disabled", "true");
  expect(screen.getByRole("option", {name: "Friends"})).not.toHaveAttribute("aria-disabled", "true");
  await u.keyboard("{Escape}");
  await u.click(submit);
  expect(api).toHaveBeenLastCalledWith("/api/posts/draft/tiktok/creator/confirm", expect.objectContaining({
    body: expect.objectContaining({options: expect.objectContaining({privacy_level: "PUBLIC_TO_EVERYONE",
      brand_content_toggle: true, brand_organic_toggle: true})}),
  }));
});

test("a private audience turns Branded content off with TikTok's reason", async () => {
  renderWithProviders(<ReviewPage />);
  await screen.findByRole("button", {name: "Post to TikTok"});
  const u = userEvent.setup();
  await choose(u, "Who can view this video", "Only me");
  await u.click(screen.getByRole("switch", {name: "Disclose post content"}));
  expect(screen.getByRole("checkbox", {name: "Branded content"})).toBeDisabled();
  expect(screen.getByText("Branded content visibility cannot be set to private.")).toBeInTheDocument();
});

test("an AI-made video starts AI-generated on and posts with the label", async () => {
  api.mockReset().mockResolvedValueOnce(videoPreview({defaults: {is_aigc: true}})).mockResolvedValue({});
  renderWithProviders(<ReviewPage />);
  const submit = await screen.findByRole("button", {name: "Post to TikTok"});
  const toggle = screen.getByRole("switch", {name: "AI-generated content"});
  expect(toggle).toBeChecked();
  const u = userEvent.setup();
  await choose(u, "Who can view this video", "Only me");
  await u.click(submit);
  expect(api).toHaveBeenLastCalledWith("/api/posts/draft/tiktok/creator/confirm", expect.objectContaining({
    body: expect.objectContaining({options: expect.objectContaining({is_aigc: true})}),
  }));
});

test("the creator turns the AI label off before posting", async () => {
  api.mockReset().mockResolvedValueOnce(videoPreview({defaults: {is_aigc: true}})).mockResolvedValue({});
  renderWithProviders(<ReviewPage />);
  const submit = await screen.findByRole("button", {name: "Post to TikTok"});
  const u = userEvent.setup();
  await u.click(screen.getByRole("switch", {name: "AI-generated content"}));
  await choose(u, "Who can view this video", "Only me");
  await u.click(submit);
  expect(api).toHaveBeenLastCalledWith("/api/posts/draft/tiktok/creator/confirm", expect.objectContaining({
    body: expect.objectContaining({options: expect.objectContaining({is_aigc: false})}),
  }));
});

test("a video with no AI default starts the label off", async () => {
  renderWithProviders(<ReviewPage />);
  await screen.findByRole("button", {name: "Post to TikTok"});
  expect(screen.getByRole("switch", {name: "AI-generated content"})).not.toBeChecked();
});

test("a video over the creator's limit names the limit and cannot be posted", async () => {
  api.mockReset().mockResolvedValueOnce(videoPreview({
    media: [{id: "file", url: "/demo.mp4", name: "demo.mp4", type: "video", duration: 90}],
  }));
  renderWithProviders(<ReviewPage />);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "This video is 1 min 30 s. This account can post videos up to 1 min.");
  expect(screen.getByRole("button", {name: "Post to TikTok"})).toBeDisabled();
});

test("photos are reordered by labelled buttons and sent to the inbox with their title", async () => {
  api.mockReset().mockResolvedValueOnce(videoPreview({
    scopes: ["video.upload"], creator: null, media: [
      {id: "a", url: "/a.jpg", name: "a.jpg", type: "image", duration: null},
      {id: "b", url: "/b.jpg", name: "b.jpg", type: "image", duration: null},
    ],
  })).mockResolvedValue({});
  renderWithProviders(<ReviewPage />);
  const submit = await screen.findByRole("button", {name: "Send to TikTok"});
  expect(screen.getByRole("button", {name: "Move photo 1 earlier"})).toBeDisabled();
  const u = userEvent.setup();
  await u.click(screen.getByRole("button", {name: "Move photo 1 later"}));
  // The moved photo takes the keyboard a frame later; type only once it has.
  await waitFor(() => expect(screen.getByRole("button", {name: "Move photo 2 earlier"})).toHaveFocus());
  await u.type(screen.getByRole("textbox", {name: "Title"}), "Trip");
  expect(screen.getByText("4/90")).toBeInTheDocument();
  expect(screen.getByText(/TikTok will send this to your TikTok inbox/)).toBeInTheDocument();
  await u.click(submit);
  expect(await screen.findByRole("status")).toHaveTextContent("Sent to your TikTok inbox");
  expect(api).toHaveBeenLastCalledWith("/api/posts/draft/tiktok/creator/confirm", expect.objectContaining({
    body: expect.objectContaining({media_ids: ["b", "a"], photo_title: "Trip",
      options: expect.objectContaining({post_type: "photo", post_mode: "MEDIA_UPLOAD", photo_cover_index: 1})}),
  }));
});

test("a creator TikTok will not let post now is told to try later", async () => {
  const { ApiError } = await import("@/services/api");
  api.mockReset().mockRejectedValue(new ApiError(422, "spam", {method: "GET", endpoint: "/api/x",
    body: {code: "tiktok_creator_cannot_post", tiktok_code: "spam_risk_too_many_posts"}}));
  renderWithProviders(<ReviewPage />);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "TikTok isn't letting this account post right now. Try again later.");
  expect(screen.queryByRole("button", {name: "Post to TikTok"})).not.toBeInTheDocument();
});

test("missing posting permission links to Channels", async () => {
  api.mockReset().mockResolvedValueOnce(videoPreview({scopes: ["user.info.basic"], creator: null}));
  renderWithProviders(<ReviewPage />);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Reconnect TikTok to let Postory post to this account.");
  expect(within(alert).getByRole("link", {name: "Go to Channels"})).toHaveAttribute("href", "/settings/channels");
});

test("an expired TikTok grant links to Channels to reconnect", async () => {
  const { ApiError } = await import("@/services/api");
  api.mockReset().mockRejectedValue(new ApiError(400, {code: "token_expired", message: "Reconnect TikTok"},
    {method: "GET", endpoint: "/api/x", body: {detail: {code: "token_expired", message: "Reconnect TikTok"}}}));
  renderWithProviders(<ReviewPage />);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Reconnect TikTok to let Postory post to this account.");
  expect(within(alert).getByRole("link", {name: "Go to Channels"})).toHaveAttribute("href", "/settings/channels");
});

test("a restricted account gets an accessible message without requesting the draft", async () => {
  context.available = false;
  renderWithProviders(<ReviewPage />);
  expect(await screen.findByRole("alert")).toHaveTextContent("unavailable for your account");
  expect(api).not.toHaveBeenCalled();
});

test("a partial calendar link opens without a preview request", async () => {
  context.params = "post=draft";
  renderWithProviders(<ReviewPage />);
  expect(await screen.findByRole("alert")).toHaveTextContent("preview link is incomplete");
  expect(screen.getByRole("link", {name: "Open calendar"})).toHaveAttribute("href", "/calendar");
  expect(api).not.toHaveBeenCalled();
});

test("a revoked preview displays a localized refusal", async () => {
  const { ApiError } = await import("@/services/api");
  api.mockReset().mockRejectedValue(new ApiError(403, "private", {method: "GET", endpoint: "/api/internal"}));
  renderWithProviders(<ReviewPage />);
  expect(await screen.findByRole("alert")).toHaveTextContent("unavailable for your account");
  expect(screen.queryByText(/internal/)).not.toBeInTheDocument();
});

test("a post with several TikTok accounts leads to the next one's review", async () => {
  context.params = "post=draft&account=creator&next=second%402027-01-05T10%3A00%3A00%2B00%3A00&next=third";
  renderWithProviders(<ReviewPage />);
  const u = userEvent.setup();
  const submit = await screen.findByRole("button", {name: "Post to TikTok"});
  expect(screen.queryByRole("link", {name: "Review the next account"})).not.toBeInTheDocument();
  await choose(u, "Who can view this video", "Only me");
  await u.click(submit);
  const next = await screen.findByRole("link", {name: "Review the next account"});
  const query = new URL(next.getAttribute("href")!, "https://x").searchParams;
  expect([query.get("post"), query.get("account"), query.get("at")]).toEqual(["draft", "second", "2027-01-05T10:00:00+00:00"]);
  expect(query.getAll("next")).toEqual(["third"]);
});
