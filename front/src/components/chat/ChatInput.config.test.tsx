/**
 * The simple Studio composer's row under the text: the format pill (post type,
 * length, languages, model) always, and the account stack once the user has an
 * account to pick. It replaced the sliders button and its "Chat config" sheet.
 */
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { ReferenceDataContext } from "@/contexts/ReferenceDataContext";
import { useChatInputState } from "@/hooks/useChatInputState";
import { makeConnector } from "@/test/factories/connectors";
import { makeReferenceData } from "@/test/factories/reference";
import { renderWithProviders, screen, waitFor } from "@/test/render";
import { makeReferenceValue } from "@/test/render/providers";
import type { ConnectorResponse } from "@/types/connector";

import { ChatInput } from "./ChatInput";

vi.mock("@/hooks/useAccessState", () => ({
  useAccessState: () => ({ state: "active", isReadOnly: false, plan: "pro", planFirst: () => false }),
}));

function Composer({ mode, connectors }: { mode: "auto"; connectors?: ConnectorResponse[] }) {
  const state = useChatInputState({ scope: "posts" });
  return <ChatInput {...state} simple modeSlug={mode} connectors={connectors} onSubmit={async () => {}} />;
}

function mount(mode: "auto", connectors?: ConnectorResponse[]) {
  const data = makeReferenceData();
  const wrap = (children: ReactNode) => (
    <ReferenceDataContext.Provider value={makeReferenceValue({ data })}>{children}</ReferenceDataContext.Provider>
  );
  return renderWithProviders(wrap(<Composer mode={mode} connectors={connectors} />));
}

describe("composer format row", () => {
  it("shows the format pill for a studio mode, no sliders button", async () => {
    const { container } = mount("auto");
    await waitFor(() => expect(screen.getByTestId("composer-format-pill")).toBeInTheDocument());
    expect(screen.queryByTestId("composer-account-stack")).not.toBeInTheDocument();
    expect(container.querySelector("svg[class*='sliders']")).toBeNull();
  });

  it("adds the account stack when there is an account to pick", async () => {
    mount("auto", [makeConnector()]);
    await waitFor(() => expect(screen.getByTestId("composer-account-stack")).toBeInTheDocument());
    expect(screen.getByTestId("composer-format-pill")).toBeInTheDocument();
  });
});
