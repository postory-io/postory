import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderToString } from "react-dom/server";
import { hydrateRoot } from "react-dom/client";
import { IntlProvider } from "react-intl";
import { describe, expect, it, vi } from "vitest";

import en from "@/locales/en.json";
import { ThemeProvider } from "@/components/providers/ThemeProvider";
import { useThemeControl } from "@/components/providers/useThemeControl";
import { ThemeToggle } from "./ThemeToggle";

function HydrationProbe({ observe }: { observe: (mounted: boolean) => void }) {
  const { mounted } = useThemeControl();
  observe(mounted);
  return null;
}

function Fixture({ observe }: { observe?: (mounted: boolean) => void }) {
  return (
    <IntlProvider locale="en" messages={en}>
      <ThemeProvider>
        {observe && <HydrationProbe observe={observe} />}
        <ThemeToggle className="theme-control" />
        <input aria-label="Draft" defaultValue="Keep this draft" />
      </ThemeProvider>
    </IntlProvider>
  );
}

describe("shared theme control", () => {
  it("keeps the icon button's geometry in the server placeholder", () => {
    const html = renderToString(<Fixture />);
    expect(html).toContain("disabled");
    expect(html).toContain('data-size="icon-sm"');
    expect(html).toContain('class="size-5"');
    expect(html).toContain("theme-control");
  });

  it("hydrates from the server snapshot without replacing the placeholder button", async () => {
    localStorage.setItem("theme", "dark");
    const snapshots: boolean[] = [];
    const observe = (mounted: boolean) => snapshots.push(mounted);
    const container = document.createElement("div");
    container.innerHTML = renderToString(<Fixture observe={observe} />);
    document.body.append(container);
    const placeholder = container.querySelector("button");
    const classes = placeholder?.className;
    expect(snapshots).toEqual([false]);
    snapshots.length = 0;
    const onRecoverableError = vi.fn();
    let root: ReturnType<typeof hydrateRoot> | undefined;
    try {
      await act(async () => {
        root = hydrateRoot(container, <Fixture observe={observe} />, { onRecoverableError });
      });
      expect(snapshots[0]).toBe(false);
      expect(snapshots.at(-1)).toBe(true);
      expect(container.querySelector("button")).toBe(placeholder);
      expect(placeholder?.className).toBe(classes);
      expect(placeholder).toHaveAccessibleName("Dark mode");
      expect(placeholder).toHaveAttribute("aria-pressed", "true");
      expect(placeholder).toBeEnabled();
      expect(onRecoverableError).not.toHaveBeenCalled();
    } finally {
      await act(async () => root?.unmount());
      container.remove();
    }
  });

  it("defaults to light, persists toggles and preserves entered form state", async () => {
    const matchMedia = window.matchMedia;
    vi.spyOn(window, "matchMedia").mockImplementation((query) => ({
      ...matchMedia(query), matches: query === "(prefers-color-scheme: dark)",
    }));
    const user = userEvent.setup();
    const view = render(<Fixture />);
    await waitFor(() => expect(document.documentElement).toHaveClass("light"));
    await user.clear(screen.getByRole("textbox", { name: "Draft" }));
    await user.type(screen.getByRole("textbox", { name: "Draft" }), "Edited draft");
    const toggle = screen.getByRole("button", { name: "Dark mode" });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    await user.click(toggle);
    expect(toggle).toHaveAccessibleName("Dark mode");
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => expect(document.documentElement).toHaveClass("dark"));
    expect(localStorage.getItem("theme")).toBe("dark");
    expect(localStorage.getItem("theme-user-set")).toBeNull();
    expect(screen.getByRole("textbox", { name: "Draft" })).toHaveValue("Edited draft");
    view.unmount();
    render(<Fixture />);
    const restoredToggle = await screen.findByRole("button", { name: "Dark mode" });
    expect(restoredToggle).toBeEnabled();
    expect(restoredToggle).toHaveAttribute("aria-pressed", "true");
    expect(document.documentElement).toHaveClass("dark");
    await user.click(restoredToggle);
    expect(restoredToggle).toHaveAccessibleName("Dark mode");
    expect(restoredToggle).toHaveAttribute("aria-pressed", "false");
    expect(localStorage.getItem("theme")).toBe("light");
  });
});
