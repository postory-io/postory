import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";

import { NotificationBell } from "@/components/layout/NotificationBell";
import { notificationFixture } from "@/test/factories/misc";
import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { screen, userEvent, waitFor } from "@/test/render";
import { renderWithAuth } from "@/test/render/auth";

it("the popup is walked by keyboard: Mark all, a notice, See all; Esc gives the bell its focus back", async () => {
  const user = userEvent.setup();
  server.use(
    http.get(api("/api/v1/notifications/unread-count"), () => HttpResponse.json({ count: 1 })),
    http.get(api("/api/v1/notifications/recent"), () => HttpResponse.json([notificationFixture()])),
  );
  renderWithAuth(<NotificationBell />, { user: makeUser() });
  await screen.findByTestId("notification-bell-badge");

  screen.getByTestId("notification-bell").focus();
  await user.keyboard("{Enter}");
  expect(await screen.findByRole("dialog", { name: "Notifications" })).toBeInTheDocument();
  const notice = await screen.findByTestId("notification-item");

  await waitFor(() => expect(screen.getByRole("button", { name: "Mark all as read" })).toHaveFocus());
  await user.tab();
  expect(notice).toHaveFocus();
  await user.tab();
  expect(screen.getByRole("link", { name: "See all" })).toHaveFocus();

  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.getByTestId("notification-bell")).toHaveFocus());
});
