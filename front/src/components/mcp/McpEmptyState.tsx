"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useIntl } from "react-intl";

import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { HomeLoop } from "@/components/landing/home/HomeLoop";
import type { LoopMedia } from "@/components/landing/home/homeMedia";
import { AUTOMATION_AGENTS, HERO_AGENTS } from "@/components/mcp/brands";
import { listApiKeys } from "@/services/apiKeys";

import { BrandGlyph, BrandMark } from "./BrandMark";
import { BRANDS } from "./aiClientBrands";
import { automationGuideHref, CONNECT_TAB_HREF } from "./guide";

/** Connected apps with nothing connected yet: which apps, the home page's Claude
 *  loop and how to start. Split out of `McpSettings` on its own seam (the empty
 *  list). `introLoop` is `homeMedia("claude")`, read by the server route. */
export function McpEmptyState({ introLoop = {} }: { introLoop?: LoopMedia } = {}) {
  const intl = useIntl();
  // Keys live on their own tab and never list here
  // (`services/mcp_grants.list_grants`), so a user whose only connection is a
  // key would read "nothing connected": point them to it. A failed read just
  // hides the line — this page has its own error for the grants.
  const [keyCount, setKeyCount] = useState(0);
  useEffect(() => {
    let active = true;
    listApiKeys()
      .then((answer) => { if (active) setKeyCount(answer.keys.length); })
      .catch(() => {});
    return () => { active = false; };
  }, []);
  return (
    <Card className="border-dashed">
      <CardContent className="flex flex-col items-center gap-3 py-12 text-center">
        {keyCount > 0 && (
          <p className="mb-2 max-w-xl text-sm text-muted-foreground" data-testid="mcp-empty-keys">
            {intl.formatMessage(
              {
                id: "mcp.manage.empty_has_keys",
                defaultMessage: "{count, plural, one {Your API key is} other {Your # API keys are}} in Settings → API keys. This tab lists AI agents you connect by signing in.",
              },
              { count: keyCount },
            )}{" "}
            <Link href="/settings/api-keys" className="whitespace-nowrap font-medium text-foreground underline underline-offset-4">
              {intl.formatMessage({ id: "mcp.manage.empty_open_keys", defaultMessage: "Open API keys" })}
            </Link>
          </p>
        )}
        {/* The apps themselves, not a plug glyph: an empty state has to
            answer "connect what?" before it asks for anything. Same
            lineup as the public page's "Works with" row — one list, in
            `features/mcp/brands` — with the catch-all chip closing it. */}
        <div aria-hidden="true" className="flex flex-wrap items-center justify-center gap-2">
          {HERO_AGENTS.map(({ brand }) => (
            <BrandMark
              key={brand}
              brand={brand}
              scope={`empty-${brand}`}
              className="size-9 rounded-lg"
              glyphClassName="size-4.5 text-[11px]"
              frameWidth="2.5px"
            />
          ))}
          {/* The catch-all is the bare mark in the chip's own colour, not
              a white tile: it stands for "anything else", not a product. */}
          <span className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-dashed px-3 text-xs text-muted-foreground">
            <BrandGlyph brand="mcp" scope="empty-mcp" className="size-3.5" />
            {intl.formatMessage({ id: "mcp.manage.any_ai_app", defaultMessage: "any AI agent" })}
          </span>
        </div>
        <div className="mt-1 flex flex-col items-center gap-2">
          <p className="text-xs font-medium text-muted-foreground">
            {intl.formatMessage({ id: "mcp.manage.automate_with", defaultMessage: "Build workflows with Make, Zapier and n8n" })}
          </p>
          <div className="flex items-center gap-2">
            {AUTOMATION_AGENTS.map(({ brand, href }) => (
              <Link
                key={brand}
                href={automationGuideHref(brand, href)}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={intl.formatMessage({ id: "mcp.manage.automation_guide", defaultMessage: "Open {app} setup guide" }, { app: BRANDS[brand].label })}
                className="tap-target rounded-lg outline-none ring-offset-background focus-visible:ring-2 focus-visible:ring-spot-text focus-visible:ring-offset-2"
              >
                <BrandMark brand={brand} scope={`empty-${brand}`} className="size-9 rounded-lg" glyphClassName="size-5" />
              </Link>
            ))}
          </div>
        </div>
        <h2 className="mt-2 font-display text-xl font-title tracking-[-.03em]">
          {intl.formatMessage({ id: "mcp.manage.empty_title", defaultMessage: "Manage your social with AI" })}
        </h2>
        {/* "MCP client" was the feature's name here; inside the app it is
            "AI apps" now, and the protocol is named once under the H1.*/}
        <p className="max-w-xl text-sm leading-relaxed text-muted-foreground">
          {intl.formatMessage({
            id: "mcp.manage.empty_intro_generation",
            defaultMessage: "Connect an AI agent or workflow to explore your posts, create drafts or have Postory's AI write them, and publish to your channels.",
          })}
        </p>
        {/* The explainer a first visit needs: the home page's Claude loop
            (HomeLoop: muted, lazy, plays only in view, the poster alone under
            reduced motion) on the same dark mat as Home's band. Was the 38 s
            MCP demo video, retired. */}
        <figure className="mt-3 w-full max-w-3xl">
          <div className="rounded-2xl border border-[color:var(--line2)] bg-[#1b1b19] p-[5px] [&_.hm-frame]:overflow-hidden [&_.hm-frame]:rounded-[11px] [&_.hm-frame>img]:block [&_.hm-frame>img]:size-full [&_.hm-frame>img]:object-cover [&_.hm-frame>video]:block [&_.hm-frame>video]:size-full [&_.hm-frame>video]:object-cover">
            <HomeLoop
              media={introLoop}
              label={intl.formatMessage({
                id: "mcp.manage.intro_loop_label",
                defaultMessage: "Claude writing a week of posts and saving them as Postory drafts",
              })}
              ratio="16/10"
            />
          </div>
          <figcaption className="mt-2 text-xs text-muted-foreground">
            {intl.formatMessage({
              id: "mcp.manage.intro_loop_caption",
              defaultMessage: "Claude writes a week of posts and saves them as Postory drafts.",
            })}
          </figcaption>
        </figure>
        {/* The Connect tab: the app picker, each app's steps and the link to its
            guide (was a link out to /features/mcp, B7b). The
            header's own control and words (McpPage); was a white "How to
            connect" under a "try asking" box, both dropped. */}
        <Button asChild size="sm" variant="accent" className="mt-3"><Link href={CONNECT_TAB_HREF} data-testid="mcp-empty-connect">{intl.formatMessage({ id: "mcp.manage.connect", defaultMessage: "Connect an agent" })}</Link></Button>
      </CardContent>
    </Card>
  );
}
