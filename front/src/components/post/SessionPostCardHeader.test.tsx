import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { makeConnector, makeXConnector } from "@/test/factories/connectors";
import { networksCatalogWithout } from "@/test/factories/networks";
import { setNetworksCatalog } from "@/lib/networkLimits";
import { renderWithAuth } from "@/test/render/auth";

import { SessionPostHeaderActions } from "./SessionPostCardHeader";

describe("generated post header controls", () => {
  it("names its icon buttons and activates the direct account button by keyboard", async () => {
    const connector = makeXConnector({ platform_username: "writer" });
    const onPickConnector = vi.fn();
    const onRemove = vi.fn();
    const onScheduleClick = vi.fn();
    const props = {
      isProcessing: false,
      connectors: [connector],
      hasDeliveryContext: false,
      activeConnId: connector.id,
      onAddToDrafts: vi.fn(),
      isAddingToPost: false,
      showSchedule: true,
      isCreatingForSchedule: false,
      onScheduleClick,
      onRemove,
      canPostToSocial: true,
      onPickConnector,
    };
    const view = renderWithAuth(
      <TooltipProvider><SessionPostHeaderActions {...props} /></TooltipProvider>,
    );

    for (const name of ["Add to drafts", "Edit & Schedule", "Post to @writer", "Remove post"]) {
      expect(screen.getByRole("button", { name })).toBeInTheDocument();
    }
    screen.getByRole("button", { name: "Post to @writer" }).focus();
    await userEvent.keyboard("{Enter}");
    expect(onPickConnector).toHaveBeenCalledExactlyOnceWith(connector);

    view.rerender(
      <TooltipProvider><SessionPostHeaderActions {...props} activeConnId={null} /></TooltipProvider>,
    );
    expect(screen.getByRole("button", { name: "More posting options" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove post" })).toBeInTheDocument();
  });

  it("offers no Post to for an account on a network the user's catalog lacks (preview access gone, S5-T3)", () => {
    setNetworksCatalog(networksCatalogWithout("instagram"));
    try {
      const instagram = makeConnector({ platform: "instagram", platform_username: "shop" });
      renderWithAuth(
        <TooltipProvider>
          <SessionPostHeaderActions
            isProcessing={false} connectors={[instagram]} hasDeliveryContext={false}
            activeConnId={instagram.id} isAddingToPost={false} showSchedule
            isCreatingForSchedule={false} onScheduleClick={vi.fn()} canPostToSocial
            onPickConnector={vi.fn()} onRemove={vi.fn()}
          />
        </TooltipProvider>,
      );
      expect(screen.queryByRole("button", { name: "Post to @shop" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "More posting options" })).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Remove post" })).toBeInTheDocument();
    } finally {
      setNetworksCatalog(null);
    }
  });

  it("publishes a post written for several accounts through Edit & Schedule, never to the main one alone", async () => {
    const connector = makeXConnector({ platform_username: "writer" });
    const onPickConnector = vi.fn();
    const onPublishAll = vi.fn();
    renderWithAuth(
      <TooltipProvider>
        <SessionPostHeaderActions
          isProcessing={false} connectors={[connector]} hasDeliveryContext={false}
          activeConnId={connector.id} isAddingToPost={false} showSchedule
          isCreatingForSchedule={false} onScheduleClick={vi.fn()} canPostToSocial
          onPickConnector={onPickConnector} publishAll={{ count: 3, onClick: onPublishAll }}
        />
      </TooltipProvider>,
    );
    expect(screen.queryByRole("button", { name: "Post to @writer" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Publish to 3 channels…" }));
    expect(onPublishAll).toHaveBeenCalledOnce();
    expect(onPickConnector).not.toHaveBeenCalled();
  });
});
