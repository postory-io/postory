import { useState } from "react";

/**
 * True from the first render `open` is, for good. A dialog loaded on its first
 * open (lazyRootDialogs) mounts then and stays mounted, so its close animation
 * plays and its state survives a reopen as when it was always mounted.
 */
export function useOpenedOnce(open: boolean): boolean {
  const [opened, setOpened] = useState(open);
  if (open && !opened) setOpened(true);
  return opened || open;
}
