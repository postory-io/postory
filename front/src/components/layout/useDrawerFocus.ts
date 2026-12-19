"use client";

import { useEffect, useRef, type RefObject } from "react";

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Focus for an off-canvas drawer (the app's mobile sidebar, the site's mobile
 * menu). The closed drawer itself is `inert` at its call site — slid off by a
 * transform alone it stayed in the tab order and the accessibility tree, so
 * Tab landed on links at x=-270 (UX). While `open`: focus moves to
 * the drawer's first control, Escape inside it closes it, and on close focus
 * goes back to what had it before (the menu button) — unless the user already
 * moved it somewhere outside the drawer.
 */
export function useDrawerFocus(
  open: boolean,
  drawerRef: RefObject<HTMLElement | null>,
  onClose: () => void,
) {
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    const drawer = drawerRef.current;
    if (!open || !drawer) return;
    const returnTo = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    drawer.querySelector<HTMLElement>(FOCUSABLE)?.focus({ preventScroll: true });

    // On the drawer, not the document: a menu portaled out of it (the account
    // dropdown) handles its own Escape without closing the drawer too.
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault();
      onCloseRef.current();
    };
    drawer.addEventListener("keydown", onKeyDown);

    return () => {
      drawer.removeEventListener("keydown", onKeyDown);
      const active = document.activeElement;
      const focusLeftDrawer = active && active !== document.body && !drawer.contains(active);
      if (returnTo?.isConnected && !focusLeftDrawer) returnTo.focus({ preventScroll: true });
    };
  }, [open, drawerRef]);
}
