"use client";

import dynamic from "next/dynamic";
import { Loader2 } from "lucide-react";

/**
 * The QR library loads only when a stalled user asks for the code — it is not
 * part of any page's main bundle.
 */
const QRCodeSVG = dynamic(() => import("qrcode.react").then((mod) => mod.QRCodeSVG), {
  ssr: false,
  loading: () => <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />,
});

/**
 * A QR code of the secure handoff link. The container is `ph-no-capture`: the
 * code IS the one-time sign-in link, so session replay must not record it.
 */
export function HandoffQrCode({ url, label }: { url: string; label: string }) {
  return (
    <div
      className="ph-no-capture flex size-44 items-center justify-center rounded-md bg-white p-2"
      data-testid="handoff-qr"
      role="img"
      aria-label={label}
    >
      <QRCodeSVG value={url} size={160} marginSize={0} />
    </div>
  );
}
