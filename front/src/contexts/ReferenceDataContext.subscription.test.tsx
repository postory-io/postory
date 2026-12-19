import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { AuthContext } from "./AuthContext";
import { ReferenceDataProvider } from "./ReferenceDataContext";
import { useReferenceData } from "@/hooks/useReferenceData";
import { makeAuthValue } from "@/test/render/providers";
import { makeUser } from "@/test/factories/user";
import { api } from "@/test/msw/base";
import { server } from "@/test/msw/server";
import type { UserResponse } from "@/types/auth";

const user = makeUser({ local_ai_available: true, local_subscriptions: { claude: true, codex: true } });
const base = { ai_models: [{ id: 1, name: "API", slug: "api", is_disabled: false, order: 1 }], modes: [], post_types: [], social_media_platforms: [], translations: [] };
function Consumer() {
  const refs = useReferenceData();
  return <><span data-testid="providers">{refs.data ? (refs.data.modelSections?.map(s => s.key).join(",") || "none") : "loading"}</span>
    <button onClick={() => { void refs.reloadQuietly(); }}>refresh status</button></>;
}
function App({ current, consumer = true }: { current: UserResponse; consumer?: boolean }) {
  return <AuthContext.Provider value={makeAuthValue({ user: current })}>
    <ReferenceDataProvider>{consumer && <Consumer />}</ReferenceDataProvider>
  </AuthContext.Provider>;
}
describe("provider opt-in reference scope", () => {
  it("removes a disabled provider immediately and stops all-off status refresh", async () => {
    const read = vi.fn();
    server.use(http.get(api("/api/references"), () => {
      read();
      return HttpResponse.json({ ...base,
        ai_models: [...base.ai_models, ...["claude", "codex"].map((key, i) => ({ id: -i - 1, slug: key, name: key, section: key, is_disabled: false, order: 100 }))],
        model_sections: ["claude", "codex"].map(key => ({ key, title: key, state: "ready", message: null, resets_at: null })),
      });
    }));
    const view = render(<App current={user} />);
    await waitFor(() => expect(screen.getByTestId("providers")).toHaveTextContent("claude,codex"));
    view.rerender(<App current={{ ...user, local_subscriptions: { claude: true, codex: false } }} />);
    expect(screen.getByTestId("providers")).toHaveTextContent(/^claude$/);
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    view.rerender(<App current={{ ...user, local_subscriptions: { claude: false, codex: false } }} />);
    expect(screen.getByTestId("providers")).toHaveTextContent(/^none$/);
    await waitFor(() => expect(read).toHaveBeenCalledTimes(3));
    fireEvent.click(screen.getByText("refresh status"));
    fireEvent.focus(window);
    await Promise.resolve();
    expect(read).toHaveBeenCalledTimes(3);
  });
  it("does not start a catalogue read when switches change on a page that never requested it", () => {
    const read = vi.fn();
    server.use(http.get(api("/api/references"), () => { read(); return HttpResponse.json(base); }));
    const view = render(<App current={user} consumer={false} />);
    view.rerender(<App current={{ ...user, local_subscriptions: { claude: false, codex: false } }} consumer={false} />);
    expect(read).not.toHaveBeenCalled();
  });
  it("keeps any provider the user turned on, a new one too, and re-reads on its switch", async () => {
    const read = vi.fn();
    const keys = ["claude", "codex", "grok"];
    server.use(http.get(api("/api/references"), () => {
      read();
      return HttpResponse.json({ ...base,
        ai_models: [...base.ai_models, ...keys.map((key, i) => ({ id: -i - 1, slug: `${key}-subscription`, name: key, section: key, is_disabled: false, order: 100 }))],
        model_sections: keys.map(key => ({ key, title: key, state: "ready", message: null, resets_at: null })),
      });
    }));
    const view = render(<App current={{ ...user, local_subscriptions: { claude: false, codex: false, grok: true } }} />);
    await waitFor(() => expect(screen.getByTestId("providers")).toHaveTextContent(/^grok$/));
    view.rerender(<App current={{ ...user, local_subscriptions: { claude: false, codex: true, grok: true } }} />);
    expect(screen.getByTestId("providers")).toHaveTextContent(/^codex,grok$/);
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
  });
});
