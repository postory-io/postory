"use client";

import { useState, useEffect, useCallback } from "react";

interface UseSidebarStateReturn {
  isMobileOpen: boolean;
  setMobileOpen: (value: boolean) => void;
  toggleMobile: () => void;
}

/**
 * The mobile drawer's open/close state. The desktop rail is always compact,
 * so there is no collapse state to keep any more.
 */
export function useSidebarState(): UseSidebarStateReturn {
  const [isMobileOpen, setIsMobileOpen] = useState(false);

  // Close mobile drawer on resize to desktop
  useEffect(() => {
    const handleResize = () => {
      if (window.innerWidth >= 768 && isMobileOpen) {
        setIsMobileOpen(false);
      }
    };
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, [isMobileOpen]);

  const setMobileOpen = useCallback((value: boolean) => {
    setIsMobileOpen(value);
  }, []);

  const toggleMobile = useCallback(() => {
    setIsMobileOpen((prev) => !prev);
  }, []);

  return { isMobileOpen, setMobileOpen, toggleMobile };
}
