"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

export default function InsightsRedirectPage() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/settings/channels");
  }, [router]);
  return null;
}
