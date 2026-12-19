import Link from "next/link";
import { GUIDES_URL } from "@/edition/site";
import { ArrowUpRight, Rss } from "lucide-react";
import { useIntl } from "react-intl";

import { HomeLoop } from "@/components/landing/home/HomeLoop";
import { AiClientLogo } from "@/components/mcp/AiClientLogo";
import { CONNECT_TAB_HREF } from "@/components/mcp/guide";
import { PlatformBadge } from "@/components/ui/platform-badge";

import type { BandMedia } from "./bandMedia";
import type { BlockHandlers } from "./BlockButton";
import { viewAttrs } from "./parts";
import type { HomeSetup } from "./setupSteps";

export interface ConnectionProps {
  setup: HomeSetup | null;
  media: BandMedia;
  handlers: BlockHandlers;
}

const AGENTS = [
  {
    id: "chatgpt",
    title: { id: "start.band.try.auto.gpt", defaultMessage: "Post from ChatGPT" },
    line: { id: "start.band.try.auto.gpt_line", defaultMessage: "Turn a conversation into a draft without leaving ChatGPT." },
    cta: { id: "start.band.try.auto.gpt_cta", defaultMessage: "Set up ChatGPT" },
  },
  {
    id: "claude",
    title: { id: "start.band.try.auto.claude", defaultMessage: "Plan your week in Claude" },
    line: { id: "start.band.try.auto.claude_line", defaultMessage: "Ask Claude to check your calendar and fill the gaps." },
    cta: { id: "start.band.try.auto.claude_cta", defaultMessage: "Set up Claude" },
  },
] as const;

const GUIDES = [
  {
    id: "codex", href: `${CONNECT_TAB_HREF}&client=codex-cli`,
    title: { id: "start.band.try.auto.other", defaultMessage: "Codex, Cursor & more" },
    line: { id: "start.band.try.auto.other_line", defaultMessage: "Turn a release into a post." },
  },
  {
    id: "n8n", href: GUIDES_URL === null ? `${CONNECT_TAB_HREF}&client=n8n` : `${GUIDES_URL}/integrations/n8n`,
    title: { id: "start.band.try.auto.workflow", defaultMessage: "Workflows with n8n" },
    line: { id: "start.band.try.auto.workflow_line", defaultMessage: "Send posts from a workflow." },
  },
  {
    id: "feeds", href: "/settings/feeds",
    title: { id: "start.band.try.auto.feeds", defaultMessage: "RSS feeds" },
    line: { id: "start.band.try.auto.feeds_line", defaultMessage: "Draft a post for each new article." },
  },
] as const;

/** Opening instructions isn't a successful connection. Only setup facts reflect a connection. */
export function TryAutomation({ setup, media, handlers }: ConnectionProps) {
  const intl = useIntl();
  const linked = setup?.account_connected;
  const channels = linked
    ? intl.formatMessage({ id: "start.band.try.auto.more", defaultMessage: "Add another channel" })
    : intl.formatMessage({ id: "start.band.try.auto.channels", defaultMessage: "Connect a social channel" });
  const click = (id: string, type: "link" | "action" = "link") => handlers.onClick("try-this", `auto-${id}`, type, "row");
  return (
    <div className="sb-integrations">
      <article className="sb-tc" {...viewAttrs("try-this", "auto-channels", 0, "row")}>
        <div className="sb-tc-art">
          <HomeLoop media={media["bento-calendar"]} label={channels} ratio="4/3" />
        </div>
        <div className="sb-tc-tx">
          <h3>{channels}</h3>
          <p>{linked
            ? intl.formatMessage({ id: "start.band.try.auto.more_line", defaultMessage: "Publish the same idea across your accounts." })
            : intl.formatMessage({ id: "start.band.try.auto.channels_line", defaultMessage: "Choose where Postory can schedule and publish your posts." })}</p>
          <div className="sb-tc-actions">
            <button type="button" className="sb-stretch" onClick={() => { click("channels", "action"); handlers.onAction("connect_account"); }}>
              {intl.formatMessage({ id: "start.band.try.auto.channel_cta", defaultMessage: "Choose channel" })}<ArrowUpRight size={16} />
            </button>
            <span className="sb-channel-logos">{["instagram", "x", "linkedin", "threads"].map((id) => <PlatformBadge key={id} platform={id} size={24} iconSize={14} />)}</span>
          </div>
        </div>
      </article>
      {AGENTS.map(({ id, title, line, cta }, i) => (
        <article className="sb-tc" key={id} {...viewAttrs("try-this", `auto-${id}`, i + 1, "row")}>
          <div className="sb-tc-art"><HomeLoop media={media[id]} label={intl.formatMessage(title)} ratio="16/10" /></div>
          <div className="sb-tc-tx">
            <h3>{intl.formatMessage(title)}</h3>
            <p>{intl.formatMessage(line)}</p>
            <div className="sb-tc-actions">
              <Link className="sb-stretch" href={`${CONNECT_TAB_HREF}&client=${id}-web`} onClick={() => click(id)}>
                {intl.formatMessage(cta)}<ArrowUpRight size={16} />
              </Link>
              <AiClientLogo brandKey={id} size="md" />
            </div>
          </div>
        </article>
      ))}
      {GUIDES.map(({ id, title, line, href }, i) => (
        <Link key={id} href={href} className="sb-guide" onClick={() => click(id)} {...viewAttrs("try-this", `auto-${id}`, i + 3, "row")}>
          {id === "feeds" ? <Rss size={24} /> : <AiClientLogo brandKey={id} size="lg" />}
          <span><strong>{intl.formatMessage(title)}</strong>{intl.formatMessage(line)}</span>
          <ArrowUpRight size={18} />
        </Link>
      ))}
    </div>
  );
}
