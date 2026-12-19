"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowRight, CodeXml, Ellipsis, Link2 } from "lucide-react";
import { useIntl } from "react-intl";

import { useOfferedConnectKeys } from "@/components/connectors/useOfferedConnectKeys";
import { AiClientLogo } from "@/components/mcp/AiClientLogo";
import { CONNECT_TAB_HREF } from "@/components/mcp/guide";
import { PlatformBadge } from "@/components/ui/platform-badge";
import { isPlatformId } from "@/lib/connectablePlatforms";

import { BlockButton, type BlockHandlers } from "./BlockButton";
import type { BandMedia } from "./bandMedia";
import type { LeadTile, Panel } from "./board";
import { HideX, viewAttrs } from "./parts";
import {
  API_GUIDE, KEY_CTA, N8N_MCP, NODE_GUIDE, PATH_LABELS, PATHS, SERVICE_NAME, keyAction,
  pathFor, serviceHref, suggestedClient, type Service, type SetupPath,
} from "./setupPaths";
import type { HomeSetup } from "./setupSteps";

function Mark({ service, large = false }: { service: Service; large?: boolean }) {
  if (isPlatformId(service)) return <PlatformBadge platform={service} size={large ? 48 : 22} iconSize={large ? 30 : 14} />;
  if (service === "api") return <CodeXml aria-hidden size={large ? 32 : 20} />;
  return <AiClientLogo brandKey={service} size={large ? "lg" : "sm"} />;
}

function Artwork({ service, media }: { service: Service | null; media: BandMedia }) {
  const shot = service === "n8n" ? "/videos/home/n8n-workflow.webp"
    : service === "chatgpt" || service === "claude" ? media[service].poster : null;
  const social = service && isPlatformId(service);
  const mark = service && <Mark service={service} large />;
  return (
    <div className="sc-art" aria-hidden>
      <div className="sc-stack">
        {/* eslint-disable @next/next/no-img-element -- same local campaign art and product captures as Try Postory */}
        {shot ? <img className="sc-shot" src={shot} alt="" /> : <>
          <img className="sc-photo" src="/images/landing/blue-depths.webp" alt="" />
          <img className="sc-photo" src="/images/landing/forest-runner.jpg" alt="" />
          <img className="sc-photo" src="/videos/video-hero/vlog-poster.webp" alt="" />
        </>}
        {service && <div className="sc-pair">
          {!social && <>{mark}<Link2 size={20} /></>}
          <span className="sc-logo"><img src="/postory.svg" alt="" /></span>
          {social && <><Link2 size={20} />{mark}</>}
        </div>}
        {/* eslint-enable @next/next/no-img-element */}
      </div>
    </div>
  );
}

interface Props {
  lead: LeadTile;
  panel: Extract<Panel, { kind: "checklist" }>;
  setup: HomeSetup;
  media: BandMedia;
  handlers: BlockHandlers;
  hide: () => void;
}

/** One active task. The header keeps the full checklist and undo controls. */
export function SetupCard({ lead, panel, setup, media, handlers, hide }: Props) {
  const { formatMessage: t } = useIntl();
  const offered = useOfferedConnectKeys();
  const channels = PATHS.channels.filter((id) => offered.includes(id));
  const suggested = suggestedClient(setup);
  const [path, setPath] = useState<SetupPath>(() => lead.id === "ai" ? pathFor(suggested ?? "chatgpt") : "channels");
  const [picked, setPicked] = useState<Partial<Record<SetupPath, Service>>>({});
  const options: readonly Service[] = path === "channels" ? channels : PATHS[path];
  const preferred = picked[path] ?? suggested;
  const service = preferred && options.includes(preferred) ? preferred : options[0];
  const channel = path === "channels";
  // An integration signup may still have the AI step first when a channel
  // is already connected. Channels should offer their first post in that case.
  const post = panel.rows.find((row) => row.id === "post" && row.cta?.kind === "prompt");
  const follow = channel && setup.account_connected ? post ?? (lead.id === "voice" ? lead : null) : null;
  const current = follow?.id ?? (channel ? "connect" : "ai");
  const isKey = service === "api" || service === "n8n";
  const pending = isKey && setup.key_pending;
  const click = (id: string, type: "link" | "action" = "link") => handlers.onClick("setup", id, type, "lead");
  const more = <><Ellipsis size={18} aria-hidden />{t({ id: "start.setup.more", defaultMessage: "More" })}</>;
  const pickChannel = (id: string) => { click(id, "action"); handlers.onAction("connect_account"); };
  const allChannels = () => pickChannel("channels-more");

  function copy() {
    if (follow) return { title: t(follow.title), line: t("line" in follow ? follow.line : follow.sub) };
    if (channel) return {
      title: setup.account_connected
        ? t({ id: "start.band.try.auto.more", defaultMessage: "Add another channel" })
        : t({ id: "start.setup.destination", defaultMessage: "Where do you want to post?" }),
      line: setup.account_connected
        ? t({ id: "start.band.try.auto.more_line", defaultMessage: "Publish the same idea across your accounts." })
        : setup.ai_connected
          ? t({ id: "start.setup.linked", defaultMessage: "Your integration is ready. Choose where to publish." })
          : t({ id: "start.setup.destination_line", defaultMessage: "Connect a channel to schedule your first post." }),
    };
    // Linked from an AI app's consent: "Set up ChatGPT" read as if nothing were connected.
    if (path === "apps") return setup.ai_connected ? {
      title: t({ id: "start.setup.ai_more", defaultMessage: "Add another AI app" }),
      line: t({ id: "start.setup.ai_more_line", defaultMessage: "Your AI app is connected. Post from another chat too." }),
    } : {
      title: t({ id: "start.setup.ai", defaultMessage: "Post from your favorite AI" }),
      line: t({ id: "start.setup.ai_line", defaultMessage: "Draft and schedule posts without leaving your chat." }),
    };
    if (service === "n8n") return {
      title: t({ id: "start.setup.node", defaultMessage: "Connect n8n to Postory" }),
      line: pending ? t({ id: "start.setup.node_test", defaultMessage: "Use your key in the Postory node and run a test workflow." })
        : t({ id: "start.setup.node_line", defaultMessage: "Use an API key with the {node}." }, {
          node: <Link href={NODE_GUIDE} onClick={() => click("n8n-guide")}>{t({ id: "start.setup.node_link", defaultMessage: "Postory node for n8n" })}</Link>,
        }),
    };
    return {
      title: t({ id: "start.setup.workflow", defaultMessage: "Automate your publishing" }),
      line: service === "api" ? pending
        ? t({ id: "start.setup.test_line", defaultMessage: "Send your first request to check that your key works." })
        : t({ id: "start.setup.api", defaultMessage: "Create an API key, then send a test request from your app." })
        : t({ id: "start.setup.workflow_line", defaultMessage: "Send a draft to Postory from your workflow." }),
    };
  }
  const { title, line } = copy();
  const skip = lead.skip && current === lead.skip ? lead.skip : null;
  const undoAI = follow && panel.rows.some((r) => r.id === "ai" && r.step?.skipped);
  return (
    <article className="sc" data-testid="start-lead" data-id={current} aria-labelledby="start-lead-title"
      data-path={follow ? undefined : path}
      {...viewAttrs("setup", current, 0, "lead")}>
      <HideX onHide={hide} />
      <Artwork service={follow ? null : service} media={media} />
      <div className="sc-body">
        <div className="sc-paths" role="group" aria-label={t({ id: "start.band.setup.title", defaultMessage: "Get Postory ready" })}>
          {(Object.keys(PATHS) as SetupPath[]).map((id) => (
            <button type="button" key={id} aria-pressed={path === id} onClick={() => {
              setPath(id);
              click(`path-${id}`, "action");
            }}>{t(PATH_LABELS[id])}</button>
          ))}
        </div>
        <h2 id="start-lead-title" aria-live="polite">{title}</h2>
        <p>{line}</p>
        {!follow && <div className="sc-services" role="group" aria-label={t(PATH_LABELS[path])}>
          {options.map((id) => (
            <button key={id} type="button" aria-pressed={service === id} onClick={() => {
              setPicked((prev) => ({ ...prev, [path]: id }));
              click(`select-${id}`, "action");
            }}><Mark service={id} />{SERVICE_NAME[id]}</button>
          ))}
          {channel && channels.length > 0 && <button type="button" onClick={allChannels}>{more}</button>}
          {path === "apps" && <Link href={CONNECT_TAB_HREF} onClick={() => click("apps-more")}>{more}</Link>}
        </div>}
        <div className="sc-actions">
          {follow?.cta ? (
            <BlockButton block="setup" entry={current} form="lead" cta={follow.cta} handlers={handlers} variant="pill" />
          ) : !service || isPlatformId(service) ? (
            // The picker, not the network's own sign-in: Instagram alone has two ways in, and only one needs a Facebook Page.
            <button type="button" className="sb-pill" data-testid="start-board-cta" onClick={() => pickChannel(service ?? "channels")}>
              {service ? t({ id: "start.setup.connect", defaultMessage: "Connect {name}" }, { name: SERVICE_NAME[service] })
                : t({ id: "start.band.setup.connect.cta", defaultMessage: "Connect a channel" })}
              <ArrowRight size={18} aria-hidden />
            </button>
          ) : (
            <Link href={serviceHref(service, pending)} className="sb-pill" data-testid="start-board-cta" onClick={() => click(service)}>
              {isKey ? t(keyAction(service, pending))
                : t({ id: "start.setup.set_up", defaultMessage: "Set up {name}" }, { name: SERVICE_NAME[service] })}
              <ArrowRight size={18} aria-hidden />
            </Link>
          )}
          {follow?.id === "post" && <button type="button" onClick={allChannels}>
            {t({ id: "start.band.try.auto.more", defaultMessage: "Add another channel" })}
          </button>}
          {service === "n8n" && <Link href={N8N_MCP} onClick={() => click("n8n-mcp")}>
            {t({ id: "start.setup.mcp", defaultMessage: "Connect via MCP" })}
          </Link>}
          {service === "api" && <Link href={pending ? "/settings/api-keys" : API_GUIDE} onClick={() => click("api-guide")}>
            {pending ? t(KEY_CTA) : t({ id: "start.setup.docs", defaultMessage: "API quickstart" })}
          </Link>}
          {skip && <button type="button" onClick={() => handlers.onSkip?.(skip)}>
            {t({ id: "start.band.setup.skip", defaultMessage: "Skip" })}
          </button>}
          {undoAI && <button type="button" data-testid="start-setup-undo-ai" onClick={() => handlers.onUndo?.("ai")}>
            {t({ id: "start.setup.undo", defaultMessage: "Undo AI skip" })}
          </button>}
        </div>
      </div>
    </article>
  );
}
