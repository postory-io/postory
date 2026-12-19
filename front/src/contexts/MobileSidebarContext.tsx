"use client";

import { createContext, useContext } from "react";

interface MobileSidebarContextValue {
  toggleMobile: () => void;
}

const MobileSidebarContext = createContext<MobileSidebarContextValue | null>(null);

export function MobileSidebarProvider({
  toggleMobile,
  children,
}: MobileSidebarContextValue & { children: React.ReactNode }) {
  return (
    <MobileSidebarContext.Provider value={{ toggleMobile }}>
      {children}
    </MobileSidebarContext.Provider>
  );
}

export function useMobileSidebar() {
  const ctx = useContext(MobileSidebarContext);
  if (!ctx) throw new Error("useMobileSidebar must be used within MobileSidebarProvider");
  return ctx;
}
