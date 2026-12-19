/**
 * Shape of one verified "how to add Postory's MCP server" section.
 *
 * Leaf module: types only, no data and no imports. `clients.chat.ts` and
 * `clients.dev.ts` hold the entries and `clients.ts` assembles them — so
 * nothing here can close a cycle (frontend standards, the re-export/TDZ note).
 *
 * Every field of every entry was written from the vendor's own current doc on
 * `CLIENTS_CHECKED_ON`, never from memory. `sources` is that doc, rendered
 * under the section so a reader can re-verify it the day a vendor moves a
 * menu.
 */

/** Which kind of surface the instructions apply to. One section per surface. */
export type McpClientSurface = "cli" | "desktop" | "web" | "ide" | "agent";

export interface McpCodeBlock {
  /** For the label only — we do not syntax-highlight. */
  language: "bash" | "json" | "toml" | "json5" | "yaml";
  /** What the block is, e.g. "One command" or "~/.codex/config.toml". */
  label: string;
  body: string;
}

export interface McpSource {
  label: string;
  url: string;
}

/**
 * Postory's agent kit for a coding agent (`agent/`, published as the public
 * `postory-io/postory-agent` repo): the skill, the slash commands where the
 * client has them, and the Postory connection, in one install. Shown before the
 * plain MCP steps ("MCP only") wherever per-client steps render: the public
 * guide, /welcome step 2 and Settings → AI agents → Connect. The commands carry
 * no server URL: the kit points at Postory Cloud's MCP server itself.
 */
export interface McpPlugin {
  /** The client's own word for it: Gemini CLI installs extensions. */
  noun: "plugin" | "extension";
  /** One line: what the one install adds, true for this client. */
  adds: string;
  /** The install commands, verbatim, run in a terminal. */
  install: McpCodeBlock;
  /** How to sign in once installed (backticks render as code). */
  signIn: string;
  /** A sign-in command run in the terminal, when the client has one. */
  signInCommand?: string;
  /** How the installed copy stays current (backticks render as code). */
  update: string;
  /** The update commands, verbatim, when updating is a command. */
  updateCommands?: string[];
  /** The public repo and the vendor's plugin doc. */
  sources: McpSource[];
}

export interface McpClient {
  /** Anchor id — a link can point straight at one section (`#claude-code`). */
  id: string;
  name: string;
  /** Who ships it. Groups the cards and disambiguates "Gemini". */
  vendor: string;
  surface: McpClientSurface;
  /** Short badge text: "CLI", "Desktop app", "Web", "Editor". */
  surfaceLabel: string;
  /** Whether a coding agent can help configure this client. */
  agentCanSetUp: boolean;
  /** No documented connection route: do not present setup or a connection test. */
  setupStatus?: "unverified";
  /** One line: what this surface is, so a reader picks the right section. */
  summary: string;
  /** A one-click button above the steps: the vendor's own page for Postory. */
  cta?: McpSource;
  /** A button into the app (signed out: register, then back to `href`). */
  appCta?: { label: string; href: string };
  /** First step using just the prefilled link, without the manual alternative. */
  quickStart?: string;
  /** Ordered steps, plain imperative sentences. */
  steps: string[];
  /** The exact command or config, with the real server URL substituted in. */
  code?: McpCodeBlock;
  /** A second form of the same thing (a config file next to a command). */
  altCode?: McpCodeBlock;
  /** Postory's plugin for this client: shown first, the steps above become "MCP only". */
  plugin?: McpPlugin;
  /**
   * Verified caveats — plan requirements, regions, "web only". Only what the
   * cited doc actually says: a surface the doc does not mention is reported as
   * not documented, never as supported.
   */
  notes?: string[];
  sources: McpSource[];
  /** When this section was checked, if not `CLIENTS_CHECKED_ON`. */
  checkedOn?: string;
  /**
   * "Try it first" for a client with no chat (an automation platform): what to
   * run first, replacing the chat prompts.
   */
  tryFirst?: { intro: string; items: string[] };
}

/** A titled run of sections in the client guide. */
export interface McpClientGroup {
  label: string;
  /** One line under the group heading. */
  line: string;
  clients: McpClient[];
}
