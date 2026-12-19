"use client";

import { useEffect, useRef, useState } from "react";
import { useIntl } from "react-intl";
import { Check, Copy } from "lucide-react";

import { DocsLink } from "@/components/mcp/apiDocsLinks";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

/**
 * The plaintext key, the one time the server ever answers it (create or
 * rotate). Copy is guarded like `McpCopySnippet`'s; the field is read-only,
 * so selecting it by hand still works. "Done" drops it from memory for good.
 */
export function ApiKeySecretCard({
  name,
  secret,
  rotated,
  onDone,
  onCopied,
  docsHref,
}: {
  name: string;
  secret: string;
  rotated: boolean;
  onDone: () => void;
  /** The docs page that shows how to call with the key, linked under it. */
  docsHref?: string;
  /** After a copy that landed in the clipboard — /welcome's analytics seam (never the key). */
  onCopied?: () => void;
}) {
  const intl = useIntl();
  const [copied, setCopied] = useState(false);
  const cardRef = useRef<HTMLDivElement>(null);
  const valueRef = useRef<HTMLElement>(null);

  // A rotate is pressed on a key card far down the list, and this card renders
  // at the panel's top: bring it into view and select the key, so the one
  // time it is shown cannot pass unseen (QA B2, 390px).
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
      onCopied?.();
    } catch {
      // Selecting the text by hand still works.
    }
  };

  return (
    <Card ref={cardRef} data-testid="api-key-secret" className="border-spot-text/40">
      <CardHeader>
        <CardTitle className="text-base">
          {intl.formatMessage({ id: "mcp.keys.secret_title", defaultMessage: "Your new key for {name}" }, { name })}
        </CardTitle>
        <CardDescription>
          {intl.formatMessage({
            id: "mcp.keys.secret_hint",
            defaultMessage: "Copy it now. You won’t be able to see it again.",
          })}
          {rotated && (
            <>
              {" "}
              {intl.formatMessage({
                id: "mcp.keys.secret_rotated_hint",
                defaultMessage: "The old key keeps working for 24 hours.",
              })}
            </>
          )}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex items-center gap-2 rounded-xl border border-border bg-muted/50 px-3 py-2">
          {/* The whole key, wrapped over as many lines as it needs (the
              WebhookSecretCard fix): a one-line input cut it off at 390 px.
              Focus selects all of it. `ph-no-capture`: never in replay or
              autocapture. */}
          <code
            ref={valueRef}
            tabIndex={0}
            data-testid="api-key-secret-value"
            aria-label={intl.formatMessage({ id: "mcp.keys.secret_label", defaultMessage: "API key" })}
            onFocus={(event) => window.getSelection()?.selectAllChildren(event.currentTarget)}
            className="ph-no-capture min-w-0 flex-1 select-all break-all bg-transparent font-mono text-[12.5px] leading-5 text-foreground outline-none"
          >
            {secret}
          </code>
          <Button variant="outline" size="sm" className="shrink-0" onClick={copy} data-testid="api-key-secret-copy">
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
        {docsHref && (
          <p className="text-sm text-muted-foreground" data-testid="api-key-secret-docs">
            {intl.formatMessage(
              { id: "mcp.keys.secret_docs", defaultMessage: "How to use this key: <link>Quickstart</link>." },
              { link: (chunks) => <DocsLink href={docsHref}>{chunks}</DocsLink> }
            )}
          </p>
        )}
        <Button size="sm" variant="outline" className="self-start" onClick={onDone} data-testid="api-key-secret-done">
          {intl.formatMessage({ id: "mcp.keys.secret_done", defaultMessage: "I’ve copied it" })}
        </Button>
      </CardContent>
    </Card>
  );
}
