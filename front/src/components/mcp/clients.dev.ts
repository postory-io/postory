/** Developer client setup, checked against the linked vendor documentation. */
import type { McpClient, McpSource } from "./clientTypes";
import { MCP_SERVER_URL } from "./server";

/** The public repo every coding agent's plugin installs from (`agent/` in this repo). */
export const PLUGIN_REPO: McpSource = {
  label: "GitHub — postory-io/postory-agent",
  url: "https://github.com/postory-io/postory-agent",
};

/** What the kit puts in a client that has slash commands (`agent/README.md` → Where it works). */
const ADDS_WITH_COMMANDS =
  "Adds the Postory skill, three `/postory` commands (plan-week, reply-inbox, daily-brief) and the Postory connection in one install.";
/** What it puts in a client without them (Codex, Gemini CLI). */
const ADDS_WITHOUT_COMMANDS = "Adds the Postory skill and the Postory connection in one install.";

export const DEV_CLIENTS: McpClient[] = [
  {
    id: "claude-code",
    name: "Claude Code",
    vendor: "Anthropic",
    surface: "cli",
    surfaceLabel: "Terminal",
    agentCanSetUp: true,
    summary: "Add Postory from the terminal, then sign in through your browser.",
    steps: [
      "Run the add command below. `--scope user` makes Postory available in every project; drop it to keep the server in this project only.",
      "Run `/mcp` inside Claude Code and choose Authenticate — or run `claude mcp login postory` — and approve the consent screen that opens in your browser.",
      "Back in `/mcp`, Postory should read ✔ Connected.",
    ],
    code: {
      language: "bash",
      label: "Terminal commands",
      body: `claude mcp add --transport http --scope user postory ${MCP_SERVER_URL}\nclaude mcp login postory`,
    },
    altCode: {
      language: "json",
      label: "Or commit it to the project — .mcp.json",
      body: `{\n  "mcpServers": {\n    "postory": {\n      "type": "http",\n      "url": "${MCP_SERVER_URL}"\n    }\n  }\n}`,
    },
    notes: [
      "If you use the project `.mcp.json` option, approve the server when Claude Code first asks to trust it.",
    ],
    plugin: {
      noun: "plugin",
      adds: ADDS_WITH_COMMANDS,
      install: {
        language: "bash",
        label: "Terminal commands",
        body: "claude plugin marketplace add postory-io/postory-agent\nclaude plugin install postory@postory-agent",
      },
      signIn: "Open Claude Code, run `/mcp`, pick `plugin:postory:postory`, choose Authenticate and approve access in your browser.",
      update: "Auto-update is off for third-party marketplaces: turn it on in `/plugin` → Marketplaces → postory-agent → Enable auto-update.",
      sources: [
        PLUGIN_REPO,
        { label: "Claude Code docs — Install and manage plugins", url: "https://code.claude.com/docs/en/discover-plugins" },
      ],
    },
    sources: [
      { label: "Claude Code docs — Connect Claude Code to tools via MCP", url: "https://code.claude.com/docs/en/mcp" },
    ],
  },
  {
    id: "codex-cli",
    name: "Codex CLI",
    vendor: "OpenAI",
    surface: "cli",
    surfaceLabel: "Terminal",
    agentCanSetUp: true,
    summary: "Add Postory by URL, then sign in through your browser.",
    steps: [
      "Run the add command below.",
      "Run `codex mcp login postory` and approve the consent screen in your browser.",
      "Start Codex; the Postory tools show up in its tool list.",
    ],
    code: {
      language: "bash",
      label: "Terminal commands",
      body: `codex mcp add postory --url ${MCP_SERVER_URL}\ncodex mcp login postory`,
    },
    altCode: {
      language: "toml",
      label: "Or edit ~/.codex/config.toml",
      body: `[mcp_servers.postory]\nurl = "${MCP_SERVER_URL}"`,
    },
    notes: [
      "Codex CLI, the ChatGPT desktop app and the Codex IDE extension share this configuration.",
    ],
    plugin: {
      noun: "plugin",
      adds: ADDS_WITHOUT_COMMANDS,
      install: {
        language: "bash",
        label: "Terminal commands",
        body: "codex plugin marketplace add postory-io/postory-agent\ncodex plugin add postory@postory-agent",
      },
      signIn: "Run `codex mcp login postory`, approve access in your browser, then start a new Codex session.",
      signInCommand: "codex mcp login postory",
      update: "To update, run `codex plugin marketplace upgrade postory-agent`, then `codex plugin add postory@postory-agent`.",
      updateCommands: ["codex plugin marketplace upgrade postory-agent", "codex plugin add postory@postory-agent"],
      sources: [PLUGIN_REPO, { label: "ChatGPT Learn — Plugins", url: "https://learn.chatgpt.com/docs/plugins" }],
    },
    sources: [
      { label: "ChatGPT Learn — Model Context Protocol (CLI)", url: "https://learn.chatgpt.com/docs/extend/mcp?surface=cli" },
    ],
  },
  {
    id: "gemini-cli",
    name: "Gemini CLI",
    vendor: "Google",
    surface: "cli",
    surfaceLabel: "Terminal",
    agentCanSetUp: true,
    summary: "Add Postory from the terminal, then authorize it inside Gemini CLI.",
    steps: [
      "Run the add command below.",
      "Run `/mcp auth postory` inside Gemini CLI and approve the consent screen.",
      "Run `/mcp` to confirm the Postory tools are listed.",
    ],
    code: {
      language: "bash",
      label: "Terminal commands",
      body: `gemini mcp add --transport http --scope user postory ${MCP_SERVER_URL}\n# then, inside Gemini CLI:  /mcp auth postory`,
    },
    altCode: {
      language: "json",
      label: "Or edit ~/.gemini/settings.json",
      body: `{\n  "mcpServers": {\n    "postory": {\n      "httpUrl": "${MCP_SERVER_URL}"\n    }\n  }\n}`,
    },
    notes: [
      "The command saves Postory for every project. Use `--scope project` to save it for the current project only.",
      "Google replaced Gemini CLI with Antigravity CLI for unpaid-tier and Google One users on 2026-06-18.",
    ],
    checkedOn: "2026-12-15",
    plugin: {
      noun: "extension",
      adds: ADDS_WITHOUT_COMMANDS,
      install: {
        language: "bash",
        label: "Terminal command",
        body: "gemini extensions install https://github.com/postory-io/postory-agent --auto-update",
      },
      signIn: "Gemini CLI opens your browser to sign in on first use; `/mcp auth postory` signs in again.",
      update: "`--auto-update` keeps it current; `gemini extensions update postory` updates it by hand.",
      updateCommands: ["gemini extensions update postory"],
      sources: [
        PLUGIN_REPO,
        { label: "Gemini CLI docs — Extension reference", url: "https://geminicli.com/docs/extensions/reference/" },
      ],
    },
    sources: [
      { label: "Gemini CLI docs — MCP servers with Gemini CLI", url: "https://geminicli.com/docs/tools/mcp-server/" },
    ],
  },
  {
    id: "cursor",
    name: "Cursor",
    vendor: "Anysphere",
    surface: "ide",
    surfaceLabel: "Editor",
    agentCanSetUp: true,
    summary: "Add Postory to your MCP configuration and enable it in Customize.",
    steps: [
      "Merge the entry below into `~/.cursor/mcp.json` for all projects, or `.cursor/mcp.json` for this project.",
      "Open Customize in the sidebar and enable Postory.",
      "Complete the Postory sign-in when Cursor prompts you and approve access.",
    ],
    code: {
      language: "json",
      label: "~/.cursor/mcp.json",
      body: `{\n  "mcpServers": {\n    "postory": {\n      "url": "${MCP_SERVER_URL}"\n    }\n  }\n}`,
    },
    plugin: {
      noun: "plugin",
      adds: ADDS_WITH_COMMANDS,
      install: {
        language: "bash",
        label: "Terminal command",
        body: "git clone https://github.com/postory-io/postory-agent ~/.cursor/plugins/local/postory",
      },
      signIn: "Restart Cursor (or run Developer: Reload Window), open Customize, enable Postory and sign in when prompted.",
      update: "To update, run `git -C ~/.cursor/plugins/local/postory pull`, then reload the window.",
      updateCommands: ["git -C ~/.cursor/plugins/local/postory pull"],
      sources: [PLUGIN_REPO, { label: "Cursor docs — Plugins", url: "https://cursor.com/docs/plugins" }],
    },
    sources: [
      { label: "Cursor docs — Model Context Protocol", url: "https://cursor.com/docs/mcp" },
    ],
  },
  {
    id: "vscode-copilot",
    name: "VS Code (GitHub Copilot)",
    vendor: "Microsoft",
    surface: "ide",
    surfaceLabel: "Editor",
    agentCanSetUp: true,
    summary: "Add Postory to VS Code and use it in agent chat.",
    steps: [
      "Merge the entry below into `.vscode/mcp.json`. For all workspaces, use MCP: Open User Configuration from the Command Palette instead.",
      "Run MCP: List Servers, select Postory and start the server. Approve the trust and sign-in prompts.",
      "Open agent chat and enable Postory in the tool picker.",
    ],
    code: {
      language: "json",
      label: ".vscode/mcp.json",
      body: `{\n  "servers": {\n    "postory": {\n      "type": "http",\n      "url": "${MCP_SERVER_URL}"\n    }\n  }\n}`,
    },
    sources: [
      { label: "VS Code docs — Use MCP servers in VS Code", url: "https://code.visualstudio.com/docs/agent-customization/mcp-servers" },
    ],
  },
  {
    id: "windsurf",
    name: "Windsurf / Devin Desktop",
    vendor: "Cognition",
    surface: "ide",
    surfaceLabel: "Editor",
    agentCanSetUp: true,
    summary: "Use the Devin CLI setup for the default Devin agent, or the separate config below for legacy Cascade.",
    steps: [
      "For the default Devin agent, run the two commands below and approve access in your browser.",
      "For legacy Cascade, merge the JSON below into `~/.codeium/windsurf/mcp_config.json`.",
      "In Cascade, open Settings → Cascade → MCP Servers, refresh the list and complete the Postory sign-in when prompted.",
    ],
    code: {
      language: "bash",
      label: "Default (Devin) agent — terminal commands",
      body: `devin mcp add -s user postory ${MCP_SERVER_URL}\ndevin mcp login postory`,
    },
    altCode: {
      language: "json",
      label: "Legacy Cascade agent — ~/.codeium/windsurf/mcp_config.json",
      body: `{\n  "mcpServers": {\n    "postory": {\n      "serverUrl": "${MCP_SERVER_URL}"\n    }\n  }\n}`,
    },
    notes: [
      "The Devin command saves Postory for all projects. Cascade uses a separate configuration and sign-in.",
      "Team settings may restrict MCP servers; Enterprise users must enable MCP in settings.",
    ],
    sources: [
      { label: "Devin docs — CLI MCP configuration (default agent)", url: "https://docs.devin.ai/cli/extensibility/mcp/configuration" },
      { label: "Devin docs — Cascade MCP (legacy agent, formerly docs.windsurf.com)", url: "https://docs.devin.ai/desktop/cascade/mcp" },
    ],
  },
  {
    id: "openclaw",
    name: "OpenClaw",
    vendor: "OpenClaw",
    surface: "agent",
    surfaceLabel: "Self-hosted agent",
    agentCanSetUp: true,
    summary: "Add Postory with OAuth enabled, then sign in through your browser.",
    steps: [
      "Run the two commands below.",
      "Open the authorization URL and approve access in Postory.",
      "Run `openclaw mcp doctor postory --probe` to verify the connection.",
    ],
    code: {
      language: "bash",
      label: "Terminal commands",
      body: `openclaw mcp add postory --url ${MCP_SERVER_URL} --transport streamable-http --auth oauth\nopenclaw mcp login postory`,
    },
    altCode: {
      language: "json5",
      label: "Or edit ~/.openclaw/openclaw.json",
      body: `{\n  mcp: {\n    servers: {\n      postory: {\n        url: "${MCP_SERVER_URL}",\n        transport: "streamable-http",\n        auth: "oauth",\n        enabled: true,\n      },\n    },\n  },\n}`,
    },
    notes: [
      "If the browser cannot reach the callback, finish with the --code command printed by OpenClaw.",
      "An existing Gateway or agent may need its configuration reloaded before Postory tools appear.",
    ],
    sources: [
      { label: "OpenClaw docs — Connect MCP servers", url: "https://docs.openclaw.ai/tools/mcp" },
      { label: "OpenClaw docs — MCP commands and OAuth", url: "https://docs.openclaw.ai/cli/mcp/registry" },
    ],
  },
  {
    // Read 2026-12-15 from Kimi Code's own MCP page.
    id: "kimi-code",
    name: "Kimi Code",
    vendor: "Moonshot AI",
    surface: "cli",
    surfaceLabel: "Terminal",
    agentCanSetUp: true,
    summary: "Add Postory to Kimi Code's MCP configuration, then sign in through your browser.",
    steps: [
      "Merge the entry below into `~/.kimi-code/mcp.json` for every project, or `.kimi-code/mcp.json` at a repository's root. Or run `/mcp-config` and add it there.",
      "Run `/mcp-config login postory` and approve access in Postory in your browser.",
      "Run `/mcp` to check that Postory is connected.",
    ],
    code: {
      language: "json",
      label: "~/.kimi-code/mcp.json",
      body: `{\n  "mcpServers": {\n    "postory": {\n      "url": "${MCP_SERVER_URL}"\n    }\n  }\n}`,
    },
    checkedOn: "2026-12-15",
    sources: [
      { label: "Kimi Code docs — MCP", url: "https://www.kimi.com/code/docs/en/kimi-code-cli/customization/mcp.html" },
    ],
  },
  {
    // Read 2026-12-15 from Hermes Agent's MCP page (hermes-agent.nousresearch.com redirects there).
    id: "hermes-agent",
    name: "Hermes Agent",
    vendor: "Nous Research",
    surface: "agent",
    surfaceLabel: "Self-hosted agent",
    agentCanSetUp: true,
    summary: "Add Postory with OAuth, then approve access in your browser.",
    steps: [
      "Run the command below.",
      "Hermes prints an authorize URL and opens your browser: sign in to Postory and approve access.",
      "In a running session, run `/reload mcp` to load Postory's tools.",
    ],
    code: {
      language: "bash",
      label: "Terminal command",
      body: `hermes mcp add postory --url ${MCP_SERVER_URL} --auth oauth`,
    },
    altCode: {
      language: "yaml",
      label: "Or edit ~/.hermes/config.yaml",
      body: `mcp_servers:\n  postory:\n    url: "${MCP_SERVER_URL}"\n    auth: oauth`,
    },
    notes: ["To sign in again, run `hermes mcp login postory`."],
    checkedOn: "2026-12-15",
    sources: [
      { label: "Hermes Agent docs — MCP", url: "https://hermesagent.com/docs/user-guide/features/mcp" },
    ],
  },
  {
    // Read 2026-09-13 from xAI's Grok Build MCP page and launch post.
    id: "grok-build",
    name: "Grok Build",
    vendor: "xAI",
    surface: "cli",
    surfaceLabel: "Terminal",
    agentCanSetUp: true,
    summary: "Add Postory from the terminal, then sign in through your browser.",
    steps: [
      "Run the command below. Add `--scope project` to save it in the current repository.",
      "Start `grok`, open `/mcps`, select postory and press `i` to sign in. Approve access in Postory.",
      "Run `grok mcp doctor postory` to check the connection.",
    ],
    code: {
      language: "bash",
      label: "Terminal commands",
      body: `grok mcp add --transport http postory ${MCP_SERVER_URL}`,
    },
    altCode: {
      language: "toml",
      label: "Or edit ~/.grok/config.toml",
      body: `[mcp_servers.postory]\nurl = "${MCP_SERVER_URL}"`,
    },
    notes: [
      "Grok Build can also load Claude Code and Cursor MCP configurations. Run `grok inspect` to check whether Postory is already configured.",
      "The launch announcement lists early beta access for SuperGrok and X Premium+ subscribers.",
    ],
    sources: [
      { label: "xAI docs — Grok Build MCP servers", url: "https://docs.x.ai/build/features/mcp-servers" },
      { label: "xAI — Introducing Grok Build", url: "https://x.ai/news/grok-build-cli" },
    ],
  },
];
