"use client";

import { useEffect, useRef, useState } from "react";
import { useIntl } from "react-intl";
import { Check, Copy } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

/**
 * A webhook's `whsec_` signing secret, the one time the server answers it
 * (create or rotate) — `ApiKeySecretCard`'s shape with a webhook's words:
 * a rotated secret replaces the old one at once.
 */
export function WebhookSecretCard({
  name,
  secret,
  rotated,
  onDone,
}: {
  name: string;
  secret: string;
  rotated: boolean;
  onDone: () => void;
}) {
  const intl = useIntl();
  const [copied, setCopied] = useState(false);
  const cardRef = useRef<HTMLDivElement>(null);
  const valueRef = useRef<HTMLElement>(null);

  useEffect(() => {
    cardRef.current?.scrollIntoView?.({ block: "center", behavior: "smooth" });
    valueRef.current?.focus({ preventScroll: true });
  }, [secret]);

  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(secret);
      setCopied(true);
    } catch {
      // Selecting the text by hand still works.
    }
  };

  return (
    <Card ref={cardRef} data-testid="webhook-secret" className="border-spot-text/40">
      <CardHeader>
        <CardTitle className="text-base">
          {intl.formatMessage({ id: "mcp.webhooks.secret_title", defaultMessage: "Signing secret for {name}" }, { name })}
        </CardTitle>
        <CardDescription>
          {intl.formatMessage({
            id: "mcp.webhooks.secret_hint",
            defaultMessage: "Copy it now and use it to verify each request. You won’t be able to see it again.",
          })}
          {rotated && (
            <>
              {" "}
              {intl.formatMessage({
                id: "mcp.webhooks.secret_rotated_hint",
                defaultMessage: "The old secret no longer signs new deliveries.",
              })}
            </>
          )}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {/* The whole secret, wrapped over as many lines as it needs: a one-line
            input cut it off at 390 px. Focus selects all of it. `ph-no-capture`:
            never in replay or autocapture. */}
        <div className="flex items-center gap-2 rounded-xl border border-border bg-muted/50 px-3 py-2">
          <code
            ref={valueRef}
            tabIndex={0}
            data-testid="webhook-secret-value"
            aria-label={intl.formatMessage({ id: "mcp.webhooks.secret_label", defaultMessage: "Signing secret" })}
            onFocus={(event) => window.getSelection()?.selectAllChildren(event.currentTarget)}
            className="ph-no-capture min-w-0 flex-1 select-all break-all bg-transparent font-mono text-[12.5px] leading-5 text-foreground outline-none"
          >
            {secret}
          </code>
          <Button variant="outline" size="sm" className="shrink-0" onClick={copy} data-testid="webhook-secret-copy">
            {copied ? (
              <>
                <Check className="mr-1.5 size-3.5 text-spot-text" aria-hidden="true" />
                {intl.formatMessage({ id: "mcp.manage.copied", defaultMessage: "Copied" })}
              </>
            ) : (
              <>
                <Copy className="mr-1.5 size-3.5" aria-hidden="true" />
                {intl.formatMessage({ id: "mcp.manage.copy", defaultMessage: "Copy" })}
              </>
            )}
          </Button>
        </div>
        <Button size="sm" variant="outline" className="self-start" onClick={onDone} data-testid="webhook-secret-done">
          {intl.formatMessage({ id: "mcp.keys.secret_done", defaultMessage: "I’ve copied it" })}
        </Button>
      </CardContent>
    </Card>
  );
}
