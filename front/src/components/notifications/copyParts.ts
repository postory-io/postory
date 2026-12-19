import type { IntlShape } from "react-intl";

/** A notification's title and body in the viewer's locale (`notificationCopy`). */
export interface NotificationCopy {
  title: string;
  body: string | null;
}

/** The facts a row's text was worded from (`data.i18n.params`). */
export type Params = Record<string, unknown>;

export function str(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

export function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** The scheduled tool a row is about, by name. */
export function toolLabel(tool: unknown, intl: IntlShape): string | null {
  switch (tool) {
    case "xdata":
      return intl.formatMessage({ id: "notifications.copy.tool.xdata", defaultMessage: "X data update" });
    default:
      return null;
  }
}
