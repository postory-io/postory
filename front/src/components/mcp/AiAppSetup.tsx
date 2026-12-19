"use client";

import { useState, type ReactNode } from "react";
import { useIntl } from "react-intl";
import { ExternalLink } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import { AiClientLogo } from "./AiClientLogo";
import { BRANDS, type BrandKey } from "./aiClientBrands";
import { CodingAgentSetup, SetupSteps, bold, type CodingAgentCopied, type SetupStep } from "./CodingAgentSetup";
import { HOSTED_LISTINGS } from "@/components/mcp/hostedListings";
import { CLAUDE_DIRECTORY_URL, claudeCustomConnectorLink } from "@/components/mcp/server";

import { MCP_GUIDE_HREF, MCP_GUIDES } from "@/components/mcp/guide";
import { McpCopySnippet } from "./McpCopySnippet";

/** What a copy or click handed over (`welcome_ai_copied{what}` on /welcome). Never the text itself. */
export type AiAppCopied = "server_url" | "claude_directory" | "claude_connector" | CodingAgentCopied;

/**
 * The MCP clients the picker offers, by their public guide id (`features/mcp`'s
 * `clients.chat.ts` / `clients.dev.ts` / `clients.automation.ts`). A coding
 * agent gets Postory's plugin first, its plain MCP commands second
 * (`CodingAgentSetup`). n8n, Zapier and Make connect over MCP too (their MCP Client node,
 * OAuth, no key), so they are here, not under the API key. "Other" is any MCP
 * client: the server URL.
 */
export const AI_APPS = [
  { id: "claude-web", brand: "claude", kind: "chat" },
  { id: "chatgpt-web", brand: "chatgpt", kind: "chat" },
  { id: "claude-code", brand: "claudeCode", kind: "dev" },
  { id: "codex-cli", brand: "codex", kind: "dev" },
  { id: "cursor", brand: "cursor", kind: "dev" },
  { id: "gemini-cli", brand: "geminiCli", kind: "dev" },
  { id: "n8n", brand: "n8n", kind: "url" },
  { id: "zapier", brand: "zapier", kind: "url" },
  { id: "make", brand: "make", kind: "url" },
  { id: "other", brand: "mcp", kind: "url" },
] as const satisfies readonly { id: string; brand: BrandKey; kind: "chat" | "dev" | "url" }[];

export type AiAppId = (typeof AI_APPS)[number]["id"];
type UrlAppId = Extract<(typeof AI_APPS)[number], { kind: "chat" | "url" }>["id"];
type DevAppId = Extract<(typeof AI_APPS)[number], { kind: "dev" }>["id"];

/**
 * A chat app, an automation or any other MCP client: short, localized steps
 * around the server URL, which sits under the step that pastes it. Claude is
 * the exception: Postory is in its connector directory,
 * so its steps open the listing, and the server URL sits below them as the
 * custom-connector fallback. The full, vendor-checked steps stay on the
 * public guide (linked below).
 */
function useUrlSteps(id: UrlAppId, url: ReactNode, claudeConnector: ReactNode): SetupStep[] {
  const intl = useIntl();
  const approve = intl.formatMessage({ id: "welcome.connect_ai.approve_step", defaultMessage: "Approve access in the Postory window that opens." });
  switch (id) {
    case "claude-web":
      // The custom connector at /mcp first: it has every tool, AI images and video too;
      // the directory listing (/mcp/claude), which leaves them out, is the line below.
      return [
        { text: intl.formatMessage({ id: "welcome.connect_ai.claude_custom_step1", defaultMessage: "In Claude, open <b>Customize → Connectors</b> (or <b>Plugins</b>), click <b>Add → Add custom connector</b>, name it <b>Postory</b> and paste this URL." }, { b: bold }), extra: claudeConnector },
        { text: intl.formatMessage({ id: "welcome.connect_ai.claude_step2", defaultMessage: "Sign in to Postory and approve access in the window that opens." }) },
        { text: intl.formatMessage({ id: "welcome.connect_ai.claude_step3", defaultMessage: "In a chat, turn Postory on under <b>+ → Connectors</b>." }, { b: bold }) },
      ];
    case "chatgpt-web":
      return [
        { text: intl.formatMessage({ id: "welcome.connect_ai.chatgpt_step1", defaultMessage: "On a computer, with ChatGPT Plus or higher, open <b>chatgpt.com → Plugins</b>, click <b>Add</b> and choose <b>Add custom MCP server</b>." }, { b: bold }) },
        { text: intl.formatMessage({ id: "welcome.connect_ai.chatgpt_step2", defaultMessage: "Name it Postory, paste the server URL, keep <b>OAuth</b>, tick <b>I understand and want to continue</b> and click <b>Create as a plugin</b>." }, { b: bold }), extra: url },
        { text: intl.formatMessage({ id: "welcome.connect_ai.chatgpt_step3", defaultMessage: "Click <b>Connect Postory</b>, then approve access in the Postory window that opens. In a chat, type <b>@Postory</b> and pick it, then write what you want." }, { b: bold }) },
      ];
    case "n8n":
      return [
        { text: intl.formatMessage({ id: "welcome.connect_ai.n8n_step1", defaultMessage: "In an n8n workflow, add an <b>MCP Client</b> node and set Server Transport to <b>Streamable HTTP</b>." }, { b: bold }) },
        { text: intl.formatMessage({ id: "welcome.connect_ai.n8n_step2", defaultMessage: "Paste the server URL into <b>MCP Endpoint URL</b> and choose <b>OAuth2</b>." }, { b: bold }), extra: url },
        { text: intl.formatMessage({ id: "welcome.connect_ai.n8n_step3", defaultMessage: "Create the credential, then approve access in the Postory window that opens." }, { b: bold }) },
      ];
    case "zapier":
      return [
        { text: intl.formatMessage({ id: "welcome.connect_ai.zapier_step1", defaultMessage: "In Zapier, choose <b>+ Add connection</b> and pick <b>MCP Client</b>." }, { b: bold }) },
        { text: intl.formatMessage({ id: "welcome.connect_ai.zapier_step2", defaultMessage: "Paste the server URL, choose <b>Streamable HTTP</b> and <b>Yes</b> for OAuth. Leave Bearer Token empty." }, { b: bold }), extra: url },
        { text: approve },
      ];
    case "make":
      return [
        { text: intl.formatMessage({ id: "welcome.connect_ai.make_step1", defaultMessage: "In a Make scenario, add the <b>MCP Client</b> module <b>Call a tool</b> and click <b>Create a connection</b>." }, { b: bold }) },
        { text: intl.formatMessage({ id: "welcome.connect_ai.make_step2", defaultMessage: "Click <b>+ New MCP Server</b>, paste the server URL and leave the token empty." }, { b: bold }), extra: url },
        { text: intl.formatMessage({ id: "welcome.connect_ai.make_step3", defaultMessage: "Click <b>Save</b>, then approve access in the Postory window that opens." }, { b: bold }) },
      ];
    case "other":
      return [
        { text: intl.formatMessage({ id: "welcome.connect_ai.other_step1", defaultMessage: "In your app, add a remote MCP server: <b>Streamable HTTP</b>, sign-in with <b>OAuth</b>." }, { b: bold }), extra: url },
        { text: approve },
      ];
  }
}

function UrlAppSteps({
  id,
  serverUrl,
  onCopied,
  testIdPrefix,
}: {
  id: UrlAppId;
  serverUrl: string;
  onCopied?: (what: AiAppCopied) => void;
  testIdPrefix: string;
}) {
  const intl = useIntl();
  const isClaude = id === "claude-web";
  // Claude's step 1: the full-catalog URL to paste, and the dialog with it filled in.
  const claudeConnector = (
    <div className="flex min-w-0 flex-col gap-2">
      <McpCopySnippet
        label={intl.formatMessage({ id: "mcp.manage.server_url", defaultMessage: "Server URL" })}
        body={serverUrl}
        testId={`${testIdPrefix}-server-url`}
        copyOnClick
        onCopied={() => onCopied?.("server_url")}
      />
      <ExternalTextLink href={claudeCustomConnectorLink(serverUrl)} testId={`${testIdPrefix}-claude-custom-connector`} onClick={() => onCopied?.("claude_connector")}>
        {intl.formatMessage({ id: "welcome.connect_ai.claude_fallback_link", defaultMessage: "Open the prefilled dialog" })}
      </ExternalTextLink>
    </div>
  );
  const url = (
    <McpCopySnippet
      label={intl.formatMessage({ id: "mcp.manage.server_url", defaultMessage: "Server URL" })}
      body={serverUrl}
      testId={`${testIdPrefix}-server-url`}
      copyOnClick
      onCopied={() => onCopied?.("server_url")}
    />
  );
  const steps = useUrlSteps(id, url, claudeConnector);
  if (!isClaude) return <SetupSteps steps={steps} testId={`${testIdPrefix}-step-list`} />;
  return (
    <>
      <SetupSteps steps={steps} testId={`${testIdPrefix}-step-list`} />
      {/* Past the 22px circle and its 12px gap, like the guide link. */}
      {/* Its entry there is the hosted Postory. */}
      {HOSTED_LISTINGS && <div className="mt-4 ml-[34px] flex min-w-0 flex-col gap-2" data-testid={`${testIdPrefix}-claude-fallback`}>
        <p className="text-xs text-muted-foreground">
          {intl.formatMessage({ id: "welcome.connect_ai.claude_directory_alt", defaultMessage: "Or add Postory from Claude's directory: everything except AI images and video." })}
        </p>
        <Button asChild size="sm" variant="outline" className="self-start">
          <a href={CLAUDE_DIRECTORY_URL} target="_blank" rel="noopener noreferrer" data-testid={`${testIdPrefix}-claude-directory`} onClick={() => onCopied?.("claude_directory")}>
            {intl.formatMessage({ id: "welcome.connect_ai.claude_directory_link", defaultMessage: "Add to Claude" })}
            <ExternalLink className="size-3.5" aria-hidden="true" />
          </a>
        </Button>
      </div>}
    </>
  );
}

/** A small external link, styled like the "Full guide" link under the steps. */
function ExternalTextLink({ href, testId, onClick, children }: { href: string; testId: string; onClick: () => void; children: ReactNode }) {
  return (
    <Button asChild variant="link" className="h-auto self-start p-0 text-xs has-[>svg]:px-0">
      <a href={href} target="_blank" rel="noopener noreferrer" data-testid={testId} onClick={onClick}>
        {children}
        <ExternalLink className="ml-1 size-3" aria-hidden="true" />
      </a>
    </Button>
  );
}

/**
 * One picker (brand marks), then the picked app's numbered steps — Claude's
 * directory listing, with the server URL as its custom-connector fallback; the
 * server URL for ChatGPT, an automation or any MCP client; for a coding agent
 * Postory's plugin, with the plain MCP commands (and Cursor's one-click
 * install) as "MCP only" — and its full guide, a link out. The one setup
 * /welcome step 2 ("AI agent (MCP)") and Settings → AI agents → Connect
 * render, so the two cannot drift.
 */
export function AiAppSetup({
  initialApp = "claude-web",
  appServerUrl,
  agentServerUrl,
  testIdPrefix,
  onPick,
  onCopied,
  onGuide,
}: {
  initialApp?: AiAppId;
  /** The URL a chat app, an automation or any other MCP client takes. */
  appServerUrl: string;
  /** The URL a coding agent's MCP only commands name. */
  agentServerUrl: string;
  /** `<prefix>-apps`, `<prefix>-app-<id>`, `<prefix>-app-steps`, `<prefix>-server-url`, `<prefix>-step-list`, `<prefix>-claude-directory`, `<prefix>-claude-fallback`, `<prefix>-claude-custom-connector`, and `CodingAgentSetup`'s. */
  testIdPrefix: string;
  onPick?: (id: AiAppId) => void;
  onCopied?: (what: AiAppCopied) => void;
  /** The full guide opened: the user is connecting. */
  onGuide?: () => void;
}) {
  const intl = useIntl();
  const [picked, setPicked] = useState<AiAppId>(initialApp);
  const app = AI_APPS.find((item) => item.id === picked) ?? AI_APPS[0];
  const label = (item: (typeof AI_APPS)[number]) =>
    item.id === "other"
      ? intl.formatMessage({ id: "welcome.connect_ai.other_app", defaultMessage: "Other" })
      : BRANDS[item.brand].label;

  return (
    <div className="flex min-w-0 flex-col gap-4" data-testid={`${testIdPrefix}-apps`}>
      <div
        role="radiogroup"
        aria-label={intl.formatMessage({ id: "welcome.connect_ai.app_picker", defaultMessage: "Your AI agent" })}
        className="grid grid-cols-2 gap-2 sm:grid-cols-5"
      >
        {AI_APPS.map((item) => {
          const active = item.id === picked;
          return (
            <button
              key={item.id}
              type="button"
              role="radio"
              aria-checked={active}
              data-testid={`${testIdPrefix}-app-${item.id}`}
              onClick={() => {
                setPicked(item.id);
                onPick?.(item.id);
              }}
              className={cn(
                "flex min-w-0 items-center gap-1.5 rounded-xl border px-2 py-2 text-left text-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-spot-text",
                active ? "border-ink bg-panel font-medium" : "border-line2 hover:border-ink/50",
              )}
            >
              <AiClientLogo brandKey={item.brand} size="md" />
              <span className="min-w-0 truncate">{label(item)}</span>
            </button>
          );
        })}
      </div>
      <div className="min-w-0 rounded-2xl border border-line2 bg-panel p-4" data-testid={`${testIdPrefix}-app-steps`} data-app={app.id}>
        {app.kind === "dev" ? (
          <CodingAgentSetup key={app.id} id={app.id as DevAppId} serverUrl={agentServerUrl} onCopied={onCopied} testIdPrefix={testIdPrefix} />
        ) : (
          <UrlAppSteps id={app.id as UrlAppId} serverUrl={appServerUrl} onCopied={onCopied} testIdPrefix={testIdPrefix} />
        )}
        {/* Under the steps' words, past the 22px circle and its 12px gap. */}
        {MCP_GUIDES && <Button asChild variant="link" className="mt-3 ml-[34px] h-auto p-0 text-xs has-[>svg]:px-0">
          <a href={app.id === "other" ? MCP_GUIDE_HREF : `${MCP_GUIDE_HREF}#${app.id}`} target="_blank" rel="noopener noreferrer" onClick={onGuide}>
            {app.id === "other"
              ? intl.formatMessage({ id: "welcome.connect_ai.all_guides", defaultMessage: "All MCP guides" })
              : intl.formatMessage({ id: "welcome.connect_ai.full_guide", defaultMessage: "Full guide for {app}" }, { app: label(app) })}
            <ExternalLink className="ml-1 size-3" aria-hidden="true" />
          </a>
        </Button>}
      </div>
    </div>
  );
}
