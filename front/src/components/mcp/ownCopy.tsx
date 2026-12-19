import type { ReactNode } from "react";

import type { ApiKey } from "@/services/apiKeys";

/**
 * Keys for people's own copies of Postory: only Postory Cloud gives them out (its half replaces this module).
 */
type OwnCopyKeyCardProps = { busy: boolean; disabled: boolean; onCreate: (name: string) => void };

export function OwnCopyKeyCard(props: OwnCopyKeyCardProps): ReactNode {
  void props;
  return null;
}

export function OwnCopyLine(props: { copy: ApiKey["copy_link"] }): ReactNode {
  void props;
  return null;
}
