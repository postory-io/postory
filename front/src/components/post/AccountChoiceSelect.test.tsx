import { useState } from "react";
import { expect, test, vi } from "vitest";
import { renderWithProviders, screen, userEvent, waitFor } from "@/test/render";
import { AccountChoiceSelect, loadChoices } from "./AccountChoiceSelect";

const api = vi.hoisted(() => vi.fn());
vi.mock("@/services/api", async (orig) => ({
  ...await orig<typeof import("@/services/api")>(), apiRequest: api,
}));

const PATH = "/api/accounts/pinterest/c1/boards";
const OLD = { value: "1", label: "Old board", detail: "public" };
const MADE = { value: "2", label: "Spring tips", detail: "public" };

function Picker() {
  const [value, setValue] = useState<string | null>(null);
  return <AccountChoiceSelect path={PATH} label="Board" value={value} required onChange={setValue} />;
}

test("a board made a moment ago stays picked when Pinterest's list does not show it yet", async () => {
  // GET (first load), POST (create), GET (refetch: Pinterest has not listed it yet).
  api.mockReset()
    .mockResolvedValueOnce({ options: [OLD], can_create: true })
    .mockResolvedValueOnce(MADE)
    .mockResolvedValueOnce({ options: [OLD], can_create: true });
  const u = userEvent.setup();
  renderWithProviders(<Picker />);

  await waitFor(() => expect(screen.getByRole("combobox", { name: "Board" })).toBeEnabled());
  await u.click(screen.getByRole("combobox", { name: "Board" }));
  await u.click(screen.getByRole("option", { name: "New board" }));
  await u.type(screen.getByRole("textbox", { name: "New board name" }), "Spring tips");
  await u.click(screen.getByRole("button", { name: "Create" }));

  expect(await screen.findByRole("combobox", { name: "Board" })).toHaveTextContent("Spring tips");
  // Focus goes back to the select, never to the page.
  expect(screen.getByRole("combobox", { name: "Board" })).toHaveFocus();
  expect(api).toHaveBeenNthCalledWith(2, PATH, { method: "POST", body: { label: "Spring tips" } });
  // The page's shared list (the panel summary reads it) holds the new board too.
  expect((await loadChoices(PATH)).options.map((option) => option.value)).toEqual(["2", "1"]);
});

test("Escape in the new-board form closes the form and stays inside it: the composer never offers to discard", async () => {
  api.mockReset().mockResolvedValueOnce({ options: [OLD], can_create: true });
  const outside = vi.fn();
  const u = userEvent.setup();
  renderWithProviders(<div onKeyDown={(event) => outside(event.key)}><Picker /></div>);

  await waitFor(() => expect(screen.getByRole("combobox", { name: "Board" })).toBeEnabled());
  await u.click(screen.getByRole("combobox", { name: "Board" }));
  await u.click(screen.getByRole("option", { name: "New board" }));
  const name = screen.getByRole("textbox", { name: "New board name" });
  // What CreatePostModal's onEscapeKeyDown reads before it offers "Discard post?".
  expect(name.closest("[data-escape-local]")).not.toBeNull();
  await u.type(name, "Half typed{Escape}");

  expect(screen.queryByRole("textbox", { name: "New board name" })).not.toBeInTheDocument();
  // Focus back on the select: the next Escape is the settings block's, not the composer's.
  expect(screen.getByRole("combobox", { name: "Board" })).toHaveFocus();
  expect(outside).not.toHaveBeenCalledWith("Escape");
});

test("Cancel in the new-board form gives focus back to the Board select", async () => {
  api.mockReset().mockResolvedValueOnce({ options: [OLD], can_create: true });
  const u = userEvent.setup();
  renderWithProviders(<Picker />);

  await waitFor(() => expect(screen.getByRole("combobox", { name: "Board" })).toBeEnabled());
  await u.click(screen.getByRole("combobox", { name: "Board" }));
  await u.click(screen.getByRole("option", { name: "New board" }));
  await u.click(screen.getByRole("button", { name: "Cancel" }));

  expect(screen.queryByRole("textbox", { name: "New board name" })).not.toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "Board" })).toHaveFocus();
});

test("a dead Pinterest sign-in says to reconnect under the select, not only \"Couldn't load\"", async () => {
  const { ApiError } = await import("@/services/apiError");
  api.mockReset().mockRejectedValueOnce(
    new ApiError(401, "Pinterest no longer accepts this account's sign-in. Reconnect Pinterest.", { body: { code: "pinterest_auth_failed" } }),
  );
  renderWithProviders(<AccountChoiceSelect path="/api/accounts/pinterest/dead/boards" label="Board" value={null} required onChange={() => {}} />);

  expect(await screen.findByTestId("account-choices-error")).toHaveTextContent("Reconnect Pinterest");
  expect(screen.getByRole("combobox", { name: "Board" })).toHaveTextContent("Couldn't load");
});
