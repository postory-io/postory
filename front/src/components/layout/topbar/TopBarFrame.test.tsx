/**
 * The bar's right-hand group stays invisible until the notices are known, so
 * their chip never mounts later and pushes Setup and the bell
 * (~0.002 CLS on every app page).
 */
import { act, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse, type JsonBodyType } from "msw";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { CalendarGateProvider } from "@/contexts/CalendarGateContext";
import { MobileSidebarProvider } from "@/contexts/MobileSidebarContext";
import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import { renderWith } from "@/test/render/providers";
import { setPathname } from "@/test/setup";

import { TopBarFrame } from "./TopBarFrame";

const ATTENTION = { accounts: [], attention: [], failed_replies: [], scope_connection_id: null };

/** A GET that answers only when the test says so. */
function held(path: string, body: () => JsonBodyType) {
  let answer!: () => void;
  const answered = new Promise<void>((resolve) => (answer = resolve));
  server.use(
    http.get(api(path), async () => {
      await answered;
      return HttpResponse.json(body());
    }),
  );
  return () => act(async () => answer());
}

function MobileSidebar({ children }: { children: ReactNode }) {
  return <MobileSidebarProvider toggleMobile={() => {}}>{children}</MobileSidebarProvider>;
}

function renderFrame() {
  return renderWith(<TopBarFrame />, { auth: { user: makeUser() }, wrappers: [MobileSidebar, CalendarGateProvider] });
}

const items = () => screen.getByTestId("app-header-items");

describe("TopBarFrame", () => {
  it("shows the group only once the notices are known", async () => {
    const answerAttention = held("/api/home/attention", () => ATTENTION);
    renderFrame();
    expect(items()).toHaveAttribute("data-settled", "false");
    expect(items()).toHaveClass("invisible");

    await answerAttention();
    await waitFor(() => expect(items()).toHaveAttribute("data-settled", "true"));
    expect(items()).not.toHaveClass("invisible");
    expect(screen.getByTestId("start-attention-chip")).toHaveTextContent("Connect your first channel");
  });

  it("holds nothing more on Home: Setup shows there too", async () => {
    setPathname("/app");
    server.use(http.get(api("/api/home/attention"), () => HttpResponse.json(ATTENTION)));
    renderFrame();
    await waitFor(() => expect(items()).toHaveAttribute("data-settled", "true"));
  });

  it("shows the group after the cap when a read hangs", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      server.use(http.get(api("/api/home/attention"), () => new Promise<never>(() => {})));
      renderFrame();
      expect(items()).toHaveAttribute("data-settled", "false");
      await act(async () => { vi.advanceTimersByTime(2500); });
      expect(items()).toHaveAttribute("data-settled", "true");
    } finally {
      vi.useRealTimers();
    }
  });
});
