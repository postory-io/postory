"use client";

import { useEffect, useState } from "react";
import { getRegistrationStatus } from "@/services/auth";

export function useRegistrationStatus() {
  const [isRegistrationEnabled, setIsRegistrationEnabled] = useState<boolean | null>(null);
  // Nobody owns this server yet: the first account takes its setup code (OWNER_CODE, own servers only).
  const [needsOwnerCode, setNeedsOwnerCode] = useState(false);
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    getRegistrationStatus()
      .then((data) => {
        setIsRegistrationEnabled(data.registration_enabled);
        setNeedsOwnerCode(data.owner_code_required);
      })
      // A failed read is not a closed registration: open. On 2026-10-27 an iOS
      // "Load failed" (all three tries, the device online) read as closed, which
      // bounces /register to /login and greys Sign up as "Available soon" for a
      // visitor while registration is open. The server refuses a sign-up itself
      // when registration is off (auth routes, services/auth, x_login_guards).
      .catch(() => setIsRegistrationEnabled(true))
      .finally(() => setIsLoading(false));
  }, []);

  return { isRegistrationEnabled, needsOwnerCode, isLoading };
}
