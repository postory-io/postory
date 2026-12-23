/**
 * Settings → Skills delete: a default skill's Delete is shown
 * disabled with a hint to turn it off instead, on its card and in its editor; the editor's
 * Delete asks in the in-app confirm dialog, then deletes and closes the editor.
 */
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { captureRequests } from "@/test/msw/record";
import { server } from "@/test/msw/server";
import { screen, userEvent, waitFor, within } from "@/test/render";
import { renderWith } from "@/test/render/providers";

import { toast } from "sonner";

import { SkillsSettings } from "./SkillsSettings";

vi.mock("sonner", () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }));

const HINT = "A default skill can’t be deleted. You can disable it instead.";

function wireSkill(id: string, slug: string, name: string, isDefault = false) {
  return {
    id, slug, name, kind: "general", description: `${name} does its thing.`, instructions: "do it", auto_apply: true,
    always: false, is_default: isDefault, enabled: true,
    order: 0, last_used_at: null, created_at: "2026-11-29T08:00:00Z", updated_at: "2026-11-29T08:00:00Z",
  };
}

function mount() {
  let skills = [wireSkill("s-pf", "fix-format", "Fix & Format", true), wireSkill("s-mine", "mine", "Mine")];
  server.use(
    http.get(api("/api/skills"), () => HttpResponse.json({ skills, limit: 50 })),
    http.delete(api("/api/skills/:id"), ({ params }) => {
      skills = skills.filter((s) => s.id !== params.id);
      return new HttpResponse(null, { status: 204 });
    }),
  );
  return renderWith(<SkillsSettings />, { auth: { user: makeUser() } });
}

const cardOf = async (name: string) =>
  (await screen.findAllByTestId("skill-card")).find((card) => within(card).queryByText(name))!;

describe("a skill's cover", () => {
  it("shows on its card as saved, and its art again once removed", async () => {
    const user = userEvent.setup();
    mount();
    let saved = { ...wireSkill("s-mine", "mine", "Mine"), cover_asset_id: "a1" as string | null, cover_url: "https://cdn.test/a1.png" as string | null };
    server.use(
      http.get(api("/api/skills"), () => HttpResponse.json({ skills: [saved], limit: 50 })),
      http.put(api("/api/skills/:id"), async ({ request }) => {
        const body = await request.json() as { cover_asset_id?: string };
        if (body.cover_asset_id === "") saved = { ...saved, cover_asset_id: null, cover_url: null };
        return HttpResponse.json(saved);
      }),
    );
    const cover = (card: HTMLElement) => within(card).getByTestId("skill-cover").querySelector("img");
    expect(cover(await cardOf("Mine"))).toHaveAttribute("src", "https://cdn.test/a1.png");
    await user.click(within(await cardOf("Mine")).getAllByRole("button", { name: "Edit skill Mine" })[0]);
    await user.click(await screen.findByRole("button", { name: "Remove cover" }));
    await user.click(screen.getByTestId("skill-save"));
    await waitFor(() => expect(screen.queryByTestId("skill-form")).toBeNull());
    expect(cover(await cardOf("Mine"))).toBeNull();
  });
});

describe("Use automatically", () => {
  it("shows a default's switch on, explains it in a tooltip, and turns it off for its command alone", async () => {
    const user = userEvent.setup();
    server.use(http.get(api("/api/skills"), () => HttpResponse.json({ skills: [
      wireSkill("s-vp", "viral-post", "Viral post", true)], limit: 50 })));
    renderWith(<SkillsSettings />, { auth: { user: makeUser() } });
    const sent: Record<string, unknown>[] = [];
    server.use(http.put(api("/api/skills/:id"), async ({ request }) => {
      const body = await request.json() as Record<string, unknown>;
      sent.push(body);
      return HttpResponse.json({ ...wireSkill("s-vp", "viral-post", "Viral post", true), ...body });
    }));
    const card = await cardOf("Viral post");
    const toggle = within(card).getByTestId("skill-auto-toggle");
    expect(toggle).toHaveAttribute("data-state", "checked");
    await user.hover(within(card).getByTestId("skill-auto-help"));
    expect((await screen.findAllByText(/only when you call it/i)).length).toBeGreaterThan(0);
    await user.click(toggle);
    await waitFor(() => expect(sent.at(-1)).toMatchObject({ auto_apply: false }));
  });

  it("shows Fix & Format's switch as any skill's: the chat formats by it on its own", async () => {
    mount();
    expect(within(await cardOf("Fix & Format")).getByTestId("skill-auto-toggle")).toBeInTheDocument();
  });
});

describe("deleting a skill", () => {
  it("shows a default's Delete disabled on its card, its hint on hover, reachable by keyboard", async () => {
    const user = userEvent.setup();
    mount();
    const card = await cardOf("Fix & Format");
    const trash = within(card).getByTestId("skill-delete");
    expect(trash).toBeDisabled();
    // The disabled button takes no pointer: the focusable span around it carries the hint.
    const holder = trash.parentElement!;
    expect(holder).toHaveAttribute("tabindex", "0");
    await user.hover(holder);
    expect((await screen.findAllByText(HINT)).length).toBeGreaterThan(0);
    // An own skill's Delete is live.
    expect(within(await cardOf("Mine")).getByTestId("skill-delete")).toBeEnabled();
  });

  it("deletes from the editor after the confirm, and Cancel keeps it", async () => {
    const user = userEvent.setup();
    const requests = captureRequests();
    mount();
    await user.click(within(await cardOf("Mine")).getAllByRole("button", { name: "Edit skill Mine" })[0]);
    const form = await screen.findByTestId("skill-form");

    await user.click(within(form).getByTestId("skill-form-delete"));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("“Mine” and its /mine command will be deleted.");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(screen.getByTestId("skill-form")).toBeInTheDocument();
    expect((await requests.matching("/api/skills/s-mine")).some((r) => r.method === "DELETE")).toBe(false);

    await user.click(within(screen.getByTestId("skill-form")).getByTestId("skill-form-delete"));
    await user.click(await screen.findByTestId("skill-confirm-delete"));
    await waitFor(() => expect(screen.queryByTestId("skill-form")).toBeNull());
    expect((await requests.matching("/api/skills/s-mine")).some((r) => r.method === "DELETE")).toBe(true);
    await waitFor(() => expect(screen.getAllByTestId("skill-card")).toHaveLength(1));
  });

  it("shows a default's Delete disabled in its editor", async () => {
    const user = userEvent.setup();
    mount();
    await user.click(within(await cardOf("Fix & Format")).getAllByRole("button", { name: "Edit skill Fix & Format" })[0]);
    const form = await screen.findByTestId("skill-form");
    expect(within(form).getByTestId("skill-form-delete")).toBeDisabled();
  });
});

describe("leaving the editor", () => {
  const edit = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(within(await cardOf("Mine")).getAllByRole("button", { name: "Edit skill Mine" })[0]);
    return screen.findByTestId("skill-form");
  };
  const closed = () => waitFor(() => expect(screen.queryByTestId("skill-form")).toBeNull());

  it("asks before Escape drops what was typed; unchanged it closes", async () => {
    const user = userEvent.setup();
    mount();
    await edit(user);
    await user.keyboard("{Escape}");
    await closed();
    expect(screen.queryByTestId("discard-changes")).toBeNull();

    await user.type(within(await edit(user)).getByDisplayValue("do it"), " slowly");
    await user.keyboard("{Escape}");
    const ask = await screen.findByTestId("discard-changes");
    await user.click(within(ask).getByRole("button", { name: "Keep editing" }));
    expect(screen.getByDisplayValue("do it slowly")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await user.click(await screen.findByTestId("discard-changes-confirm"));
    await closed();
  });
});

describe("a list that could not be read", () => {
  it("says so with a Retry, never as an empty account, and keeps ?edit=<id> for it", async () => {
    const user = userEvent.setup();
    mount();
    let down = true;
    server.use(http.get(api("/api/skills"), () => down
      ? HttpResponse.json({ detail: "down" }, { status: 500 })
      : HttpResponse.json({ skills: [wireSkill("s-mine", "mine", "Mine")], limit: 50 })));
    window.history.replaceState(null, "", "/settings/skills?edit=s-mine");
    const failed = await screen.findByTestId("skills-failed");
    expect(failed).toHaveTextContent("Couldn’t load your skills");
    expect(window.location.search).toBe("?edit=s-mine");
    down = false;
    await user.click(within(failed).getByRole("button", { name: "Retry" }));
    expect(within(await screen.findByTestId("skill-form")).getByDisplayValue("Mine")).toBeInTheDocument();
    expect(window.location.search).toBe("");
  });
});

describe("a refusal that opens its own dialog", () => {
  it("adds no failure toast under it", async () => {
    const user = userEvent.setup();
    vi.mocked(toast.error).mockClear();
    mount();
    const asked = vi.fn();
    server.use(http.put(api("/api/skills/:id"), () => {
      asked();
      return HttpResponse.json({ detail: { code: "credit_limit", message: "No credits left." } }, { status: 402 });
    }));
    await user.click(within(await cardOf("Mine")).getByTestId("skill-auto-toggle"));
    await waitFor(() => expect(asked).toHaveBeenCalled());
    await waitFor(() => expect(within(screen.getAllByTestId("skill-card")[1]).getByTestId("skill-auto-toggle")).toHaveAttribute("data-state", "checked"));
    expect(toast.error).not.toHaveBeenCalled();
  });
});
