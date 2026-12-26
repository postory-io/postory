"use client";

import { useState, type ReactNode } from "react";
import { useIntl } from "react-intl";

import { DEV_CLIENTS } from "@/components/mcp/clients.dev";
import { MCP_SERVER_URL } from "@/components/mcp/server";
import { StepTick } from "@/components/onboarding/OnboardingItemRow";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import "@/components/onboarding/setup.css";

import { McpCopySnippet } from "./McpCopySnippet";
import { HOSTED_LISTINGS } from "@/components/mcp/hostedListings";

/** The coding agents with Postory's plugin (`clients.dev.ts` → `plugin`), in picker order. */
export const CODING_AGENTS = ["claude-code", "codex-cli", "gemini-cli", "cursor"] as const;
export type CodingAgentId = (typeof CODING_AGENTS)[number];

/** What a copy or click hands over (`welcome_ai_copied{what}` on /welcome). */
export type CodingAgentCopied = "plugin_command" | "command" | "deeplink_cursor";

type Way = "plugin" | "mcp";

/** Cursor's one-click install: base64 of the server's `mcp.json` entry. */
export function cursorInstallUrl(serverUrl: string): string {
  const config = btoa(JSON.stringify({ url: serverUrl }));
  return `cursor://anysphere.cursor-deeplink/mcp/install?name=postory&config=${encodeURIComponent(config)}`;
}

/** A guide snippet, pointed at this workspace's server URL. */
export function withServerUrl(body: string, serverUrl: string): string {
  return body.split(MCP_SERVER_URL).join(serverUrl);
}

/** One numbered step: its words, and what it hands over (a command, a button) under them. */
export type SetupStep = { text: ReactNode; extra?: ReactNode };

/** The key UI names in a step, in bold (`<b>` in the message). */
export const bold = (chunks: ReactNode[]) => <strong className="font-semibold">{chunks}</strong>;
/** A command or menu path inside a sentence (`<c>` in the message). */
const code = (chunks: ReactNode[]) => (
  <code className="rounded bg-muted px-1 py-px font-mono text-[12.5px] [overflow-wrap:anywhere]">{chunks}</code>
);

/** Numbered rows with Home's setup circles ("Get Postory ready"). */
export function SetupSteps({ steps, testId }: { steps: SetupStep[]; testId?: string }) {
  return (
    <ol className="flex min-w-0 flex-col gap-3.5" data-testid={testId}>
      {steps.map((step, index) => (
        <li key={index} className="flex min-w-0 gap-3">
          <StepTick state="open" number={index + 1} />
          <div className="flex min-w-0 flex-1 flex-col gap-2.5 pt-px text-sm leading-relaxed">
            <p>{step.text}</p>
            {step.extra}
          </div>
        </li>
      ))}
    </ol>
  );
}

/** The localized words around the plugin's commands; the commands are the guide's own. */
function usePluginText(id: CodingAgentId, updateCommands: string[]) {
  const intl = useIntl();
  const [first = "", second = ""] = updateCommands;
  const withCommands = intl.formatMessage({
    id: "mcp.connect.plugin_adds_commands",
    defaultMessage: "Adds the Postory skill, three /postory commands and the Postory connection in one install.",
  });
  const withoutCommands = intl.formatMessage({
    id: "mcp.connect.plugin_adds",
    defaultMessage: "Adds the Postory skill and the Postory connection in one install.",
  });
  switch (id) {
    case "claude-code":
      return {
        adds: withCommands,
        signIn: intl.formatMessage(
          { id: "mcp.connect.plugin_signin_claude_code", defaultMessage: "Open Claude Code, run <c>/mcp</c>, pick <c>plugin:postory:postory</c>, choose <b>Authenticate</b> and approve access in your browser." },
          { b: bold, c: code },
        ),
        update: intl.formatMessage(
          { id: "mcp.connect.plugin_update_claude_code", defaultMessage: "Updates: auto-update is off for third-party plugins. Turn it on in <c>/plugin</c> → Marketplaces → postory-agent." },
          { c: code },
        ),
      };
    case "codex-cli":
      return {
        adds: withoutCommands,
        signIn: intl.formatMessage({
          id: "mcp.connect.plugin_signin_codex",
          defaultMessage: "Sign in with this command, approve access in your browser, then start a new Codex session.",
        }),
        update: intl.formatMessage(
          { id: "mcp.connect.plugin_update_codex", defaultMessage: "To update, run {first}, then {second}." },
          { first: code([first]), second: code([second]) },
        ),
      };
    case "gemini-cli":
      return {
        adds: withoutCommands,
        signIn: intl.formatMessage(
          { id: "mcp.connect.plugin_signin_gemini", defaultMessage: "Start Gemini CLI, then run <c>/mcp auth postory</c> to sign in: it opens your browser." },
          { c: code },
        ),
        update: intl.formatMessage(
          { id: "mcp.connect.plugin_update_gemini", defaultMessage: "Updates itself (<c>--auto-update</c>); {command} updates it by hand." },
          { c: code, command: code([first]) },
        ),
      };
    case "cursor":
      return {
        adds: withCommands,
        signIn: intl.formatMessage(
          { id: "mcp.connect.plugin_signin_cursor", defaultMessage: "Restart Cursor (or run <b>Developer: Reload Window</b>), open <b>Customize</b>, enable Postory and sign in when prompted." },
          { b: bold },
        ),
        update: intl.formatMessage(
          { id: "mcp.connect.plugin_update_cursor", defaultMessage: "To update, run {command}, then reload the window." },
          { command: code([first]) },
        ),
      };
  }
}

/** The plain MCP route's one-line hint per agent (shown in Settings and /welcome alike). */
function useMcpHint(id: CodingAgentId): string {
  const intl = useIntl();
  switch (id) {
    case "claude-code":
      return intl.formatMessage({ id: "mcp.connect.claude_code_hint", defaultMessage: "Run both commands: the first adds Postory, the second signs you in through your browser." });
    case "codex-cli":
      return intl.formatMessage({ id: "mcp.connect.codex_hint", defaultMessage: "Add Postory by URL, then sign in through your browser." });
    case "gemini-cli":
      return intl.formatMessage({ id: "mcp.connect.gemini_hint", defaultMessage: "Add Postory, then run /mcp auth postory inside Gemini CLI." });
    case "cursor":
      return intl.formatMessage({ id: "mcp.connect.cursor_hint", defaultMessage: "Add Postory in one click, or merge this into ~/.cursor/mcp.json." });
  }
}

/**
 * A coding agent's setup inside `AiAppSetup` (/welcome step 2 and Settings → AI
 * agents → Connect). Postory's plugin first
 * (the skill, the commands where the client has them and the connection in
 * one install), then "MCP only": the connection alone, the guide's plain
 * commands pointed at `serverUrl`. Every command is the public guide's own
 * (`features/mcp/clients.dev.ts`); only the words around them are localized.
 */
export function CodingAgentSetup({
  id,
  serverUrl,
  onCopied,
  testIdPrefix,
}: {
  id: CodingAgentId;
  /** The MCP-only snippets' server URL; the plugin carries its own. */
  serverUrl: string;
  onCopied?: (what: CodingAgentCopied) => void;
  /** `<prefix>-plugin-command`, `<prefix>-command`, `<prefix>-cursor-install`, `<prefix>-way-plugin|mcp`. */
  testIdPrefix: string;
}) {
  const intl = useIntl();
  // The published plugin connects to Postory Cloud alone, so a server of one's own is added by its address.
  const [way, setWay] = useState<Way>(HOSTED_LISTINGS ? "plugin" : "mcp");
  const client = DEV_CLIENTS.find((item) => item.id === id);
  const plugin = client?.plugin;
  const pluginText = usePluginText(id, plugin?.updateCommands ?? []);
  const hint = useMcpHint(id);
  if (!client?.code || !plugin) return null;

  const terminal = intl.formatMessage({ id: "mcp.connect.terminal", defaultMessage: "Terminal" });
  const ways: { value: Way; label: string }[] = [
    {
      value: "plugin",
      label:
        plugin.noun === "extension"
          ? intl.formatMessage({ id: "mcp.connect.way_extension", defaultMessage: "Extension" })
          : intl.formatMessage({ id: "mcp.connect.way_plugin", defaultMessage: "Plugin" }),
    },
    { value: "mcp", label: intl.formatMessage({ id: "mcp.connect.way_mcp", defaultMessage: "MCP only" }) },
  ];
  const approve = intl.formatMessage({ id: "mcp.connect.approve_step", defaultMessage: "Approve access in the Postory tab that opens." });

  const pluginSteps: SetupStep[] = [
    {
      text: intl.formatMessage({ id: "mcp.connect.plugin_install_step", defaultMessage: "Install it from your terminal." }),
      extra: (
        <McpCopySnippet
          label={terminal}
          body={plugin.install.body}
          testId={`${testIdPrefix}-plugin-command`}
          copyOnClick
          onCopied={() => onCopied?.("plugin_command")}
        />
      ),
    },
    {
      text: pluginText.signIn,
      extra: plugin.signInCommand ? (
        <McpCopySnippet
          label={terminal}
          body={plugin.signInCommand}
          testId={`${testIdPrefix}-plugin-signin`}
          copyOnClick
          onCopied={() => onCopied?.("plugin_command")}
        />
      ) : undefined,
    },
  ];

  const mcpSteps: SetupStep[] = [
    {
      text: hint,
      extra: (
        <>
          {id === "cursor" && (
            <Button asChild size="sm" variant="outline" className="self-start">
              <a href={cursorInstallUrl(serverUrl)} data-testid={`${testIdPrefix}-cursor-install`} onClick={() => onCopied?.("deeplink_cursor")}>
                {intl.formatMessage({ id: "mcp.connect.cursor_install", defaultMessage: "Add to Cursor" })}
              </a>
            </Button>
          )}
          <McpCopySnippet
            label={id === "cursor" ? client.code.label : terminal}
            body={withServerUrl(client.code.body, serverUrl)}
            testId={`${testIdPrefix}-command`}
            copyOnClick
            onCopied={() => onCopied?.("command")}
          />
        </>
      ),
    },
    { text: approve },
  ];

  return (
    <div className="flex min-w-0 flex-col gap-3.5" data-testid={`${testIdPrefix}-coding-agent`} data-way={way}>
      {HOSTED_LISTINGS && (<div
        role="radiogroup"
        aria-label={intl.formatMessage({ id: "mcp.connect.way_label", defaultMessage: "How to add Postory" })}
        className="inline-flex self-start rounded-full border border-line2 bg-card p-0.5"
      >
        {ways.map((option) => (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={way === option.value}
            data-testid={`${testIdPrefix}-way-${option.value}`}
            onClick={() => setWay(option.value)}
            className={cn(
              "inline-flex h-7 items-center rounded-full px-3 text-xs pointer-coarse:h-10 pointer-coarse:px-4 font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-spot-text",
              way === option.value ? "bg-ink text-background" : "text-ink hover:text-spot-text",
            )}
          >
            {option.label}
          </button>
        ))}
      </div>)}
      {HOSTED_LISTINGS && <p className="text-sm leading-relaxed text-muted-foreground">
        {way === "plugin"
          ? pluginText.adds
          : intl.formatMessage({ id: "mcp.connect.mcp_only_line", defaultMessage: "The connection alone: no skill or commands, nothing to update." })}
      </p>}
      <SetupSteps steps={way === "plugin" ? pluginSteps : mcpSteps} testId={`${testIdPrefix}-step-list`} />
      {way === "plugin" && (
        <p className="ml-[34px] text-xs leading-relaxed text-muted-foreground" data-testid={`${testIdPrefix}-plugin-update`}>
          {pluginText.update}
        </p>
      )}
    </div>
  );
}
