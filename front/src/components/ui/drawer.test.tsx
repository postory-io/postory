/**
 * A drawer on a phone turned on its side and back: vaul's height, set in pixels while a field
 * had the focus, stayed at the sideways one.
 */
import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "./drawer";

const viewport = Object.assign(new EventTarget(), { width: 390, height: 844, offsetTop: 0 });
const size = (width: number, height: number, keyboard = 0) => {
  vi.stubGlobal("innerWidth", width);
  vi.stubGlobal("innerHeight", height);
  viewport.height = height - keyboard;
};
const resized = async () => {
  viewport.dispatchEvent(new Event("resize"));
  await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
};

beforeEach(() => {
  vi.stubGlobal("visualViewport", viewport);
  size(390, 844);
});
afterEach(() => vi.unstubAllGlobals());

it("is as tall as its content again once the phone has turned, and keeps vaul's height under a keyboard", async () => {
  render(
    <Drawer open>
      <DrawerContent data-testid="drawer"><DrawerTitle>Skill</DrawerTitle><DrawerDescription>New</DrawerDescription></DrawerContent>
    </Drawer>,
  );
  const drawer = screen.getByTestId("drawer");
  drawer.style.height = "400px";
  await resized(); // not turned: vaul's own
  expect(drawer.style.height).toBe("400px");

  size(844, 390, 200);
  await resized(); // turned, the keyboard up
  expect(drawer.style.height).toBe("400px");

  size(390, 844);
  await resized();
  expect(drawer.style.height).toBe("");
});
