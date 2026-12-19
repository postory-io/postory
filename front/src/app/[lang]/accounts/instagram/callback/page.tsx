"use client";

import { Suspense } from "react";
import { Loader2 } from "lucide-react";

import { StatusFrame } from "@/components/auth/StatusFrame";
import { MetaCallbackView } from "@/components/connectors/meta/MetaCallbackView";

export default function InstagramCallbackPage() {
  // useSearchParams() needs a Suspense boundary outside (protected)'s layout.
  return (
    <Suspense
      fallback={
        <StatusFrame>
          <div className="pa-status-box flex justify-center">
            <Loader2 className="size-8 animate-spin text-spot-text" />
          </div>
        </StatusFrame>
      }
    >
      <MetaCallbackView network="instagram" />
    </Suspense>
  );
}
