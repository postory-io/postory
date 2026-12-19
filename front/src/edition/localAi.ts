/**
 * How this server's own AI subscriptions are started (`local_ai/README.md`): the bridge is a compose profile,
 * on while `.env` names it.
 */

/** The line `.env` needs before the bridge starts with the rest. */
export const SUBSCRIPTIONS_ENV_LINE: string | null = "COMPOSE_PROFILES=subscriptions";

/** Starts the bridge, rebuilding it after an update. */
export const START_COMMAND = "docker compose up -d --build";
