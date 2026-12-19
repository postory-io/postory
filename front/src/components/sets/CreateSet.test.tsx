/**
 * Settings → Sets' Create set (the same modal, titled Create Set, one green Save set in the
 * footer, no date, draft or schedule): the Set is saved off a draft the composer writes, and that draft goes, so nothing reaches the calendar.
 */
import { HttpResponse, http } from "msw";
import { vi } from "vitest";

vi.setConfig({ testTimeout: 30_000 });
vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

import { CreatePostModal } from "@/components/post/CreatePostModal";
import { makeBlueskyConnector, makeXConnector } from "@/test/factories/connectors";
import { server } from "@/test/msw/server";
import { captureRequests } from "@/test/msw/record";
import { renderWith } from "@/test/render/providers";
import { screen, userEvent, waitFor, within } from "@/test/render";

import { resetPostSetsCache } from "./usePostSets";

const x = makeXConnector({ platform_username: "alice" });
const bluesky = makeBlueskyConnector({ platform_username: "bob.bsky.social" });
const SET = {
  id: "5b0f6f7e-0000-4000-8000-000000000001", name: "Weekly", accounts: [], parts: [], labels: [],
  created_at: "2026-12-16T09:00:00Z", updated_at: "2026-12-16T09:00:00Z",
};

function openForm(answer: () => Response) {
  server.use(
    http.get("*/api/sets", () => HttpResponse.json({ sets: [] })),
    http.post("*/api/sets", () => answer()),
    http.delete("*/api/posts/:id", () => new HttpResponse(null, { status: 204 })),
  );
  const onOpenChange = vi.fn();
  renderWith(
    <CreatePostModal
      open setMode onOpenChange={onOpenChange} connectors={[x, bluesky]} filterConnectionId={null}
      onPostCreated={vi.fn()}
    />,
    { auth: true, referenceData: true },
  );
  return { onOpenChange, requests: captureRequests() };
}

beforeEach(() => resetPostSetsCache());

describe("Create Set", () => {
  it("is the post composer under its own title, with Save set alone in the footer", async () => {
    openForm(() => HttpResponse.json(SET, { status: 201 }));
    expect(await screen.findByRole("heading", { name: "Create Set" })).toBeInTheDocument();
    expect(screen.getByTestId("composer-primary")).toHaveTextContent("Save set");
    expect(screen.getByTestId("composer-primary")).toBeDisabled();
    expect(screen.getByTestId("composer-preview")).toBeInTheDocument();
    const footer = within(screen.getByTestId("composer-footer")).getAllByRole("button").map((button) => button.textContent);
    expect(footer).toEqual(["Tags", "Save set"]);
    // A Set keeps no media, so its card offers none.
    expect(screen.queryByRole("button", { name: /media|AI image|AI video/i })).not.toBeInTheDocument();
  });

  it("saves the Set under its name and deletes the draft it was read from", async () => {
    const user = userEvent.setup({ delay: null });
    const { onOpenChange, requests } = openForm(() => HttpResponse.json(SET, { status: 201 }));
    await user.click(await screen.findByRole("button", { name: /^@alice · / }));
    await user.click(screen.getByTestId("composer-primary"));
    await user.type(await screen.findByTestId("set-name-input"), "Weekly");
    await user.click(screen.getByTestId("set-name-save"));
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    const [saved] = (await requests.matching(/\/api\/sets$/)).filter((r) => r.method === "POST");
    const body = saved.jsonBody as { post_id: string; name: string };
    expect(body.name).toBe("Weekly");
    const gone = (await requests.matching(new RegExp(`/api/posts/${body.post_id}$`))).filter((r) => r.method === "DELETE");
    expect(gone).toHaveLength(1);
  });
});
