/**
 * The voice-training toast (`id: "voice-training"`, `duration: Infinity`) lives
 * in the app-global Sonner Toaster, but the accounts page is its only owner:
 * only that page's effects update and dismiss it. If the page unmounts without
 * dismissing, the toast survives navigation as a frozen infinite spinner that
 * only a full reload can clear.
 */
import { toast } from "sonner";
import { describe, expect, it, vi } from "vitest";

import ConnectorsPage from "@/app/[lang]/settings/channels/page";

import { processingConnector } from "@/test/factories/connectors";
import { connectorHandlers, usageHandlers } from "@/test/msw/handlers";
import { server } from "@/test/msw/server";
import { renderWithAuth } from "@/test/render/auth";
import { waitFor } from "@/test/render";

vi.mock("sonner", async () => (await import("@/test/fakes/toast")).sonnerMock());

const TRAINING_TOAST_ID = "voice-training";

describe("voice-training toast lifecycle", () => {
  it("dismisses the training toast when the accounts page unmounts mid-training", async () => {
    server.use(
      ...connectorHandlers([processingConnector("analyzing_style")]),
      ...usageHandlers(),
    );

    const { unmount } = renderWithAuth(<ConnectorsPage />);

    await waitFor(() =>
      expect(toast.loading).toHaveBeenCalledWith(
        expect.stringContaining("Analysing your posts"),
        expect.objectContaining({ id: TRAINING_TOAST_ID }),
      ),
    );

    // Navigating away unmounts the page — the only code able to update or
    // dismiss this toast. It must not outlive its owner.
    unmount();

    expect(toast.dismiss).toHaveBeenCalledWith(TRAINING_TOAST_ID);
  });
});
