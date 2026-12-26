import { useEffect, type RefObject } from "react";

/** Less than this off the page's height is a browser bar, not a keyboard (as in ui/drawer.tsx). */
const KEYBOARD_PX = 60;

/**
 * iOS lays its keyboard over the page: no CSS unit shrinks, Safari only pans to the caret, and what
 * stands at the page's foot (the chat's Send, a sticky Save) is left under the keys. While a field
 * of the shell is typed in, the shell is as tall as what is still seen (`--app-h`). Android
 * shrinks the page itself (`interactiveWidget`, the root layout), so there it has nothing to do.
 */
export function useKeyboardInset(shellRef: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport || !window.matchMedia?.("(pointer: coarse)").matches) return;
    const fit = () => {
      const shell = shellRef.current;
      if (!shell) return;
      const field = document.activeElement;
      // A dialog's or a drawer's field stands outside the shell, and they mind the keyboard themselves.
      const typing = field !== null && field !== document.body && shell.contains(field);
      const covered = window.innerHeight - viewport.height > KEYBOARD_PX && viewport.scale < 1.05;
      if (!typing || !covered) {
        shell.style.removeProperty("--app-h");
        return;
      }
      shell.style.setProperty("--app-h", `${viewport.height}px`);
      field.scrollIntoView({ block: "nearest" });
      window.scrollTo(0, 0);
    };
    viewport.addEventListener("resize", fit);
    return () => viewport.removeEventListener("resize", fit);
  }, [shellRef]);
}
