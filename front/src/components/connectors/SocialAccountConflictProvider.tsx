"use client";

import { useEffect, useState } from "react";

import { SocialAccountConflictModal } from "@/components/providers/lazyRootDialogs";
import { useAuth } from "@/hooks/useAuth";
import { useOpenedOnce } from "@/hooks/useOpenedOnce";
import {
  markFullPageNavigation,
  setSocialAccountConflictHandler,
  type SocialAccountConflictDetail,
} from "@/services/api";

interface SocialAccountConflictProviderProps {
  children: React.ReactNode;
}

export function SocialAccountConflictProvider({
  children,
}: SocialAccountConflictProviderProps) {
  const { logout } = useAuth();
  const [conflict, setConflict] = useState<SocialAccountConflictDetail | null>(null);
  // The modal loads on the first conflict (SocialAccountConflictModal).
  const mounted = useOpenedOnce(conflict !== null);

  useEffect(() => {
    setSocialAccountConflictHandler(setConflict);
    return () => setSocialAccountConflictHandler(null);
  }, []);

  const switchAccount = () => {
    setConflict(null);
    logout();
    markFullPageNavigation();
    window.location.assign("/login");
  };

  return (
    <>
      {children}
      {mounted && (
        <SocialAccountConflictModal
          conflict={conflict}
          onClose={() => setConflict(null)}
          onSwitchAccount={switchAccount}
        />
      )}
    </>
  );
}
