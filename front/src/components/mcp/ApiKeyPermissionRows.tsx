"use client";

import { useIntl } from "react-intl";

import { McpPermissionRow } from "@/components/mcp/McpPermissionRow";
import { consentScopes, MCP_PERMISSIONS } from "@/components/mcp/permissions";

/** The optional rows ticked after a box is flipped, prerequisites kept (`consentScopes`). */
export function toggledScopes(current: string[], scope: string, on: boolean): string[] {
  return consentScopes(on ? [...current, scope] : current.filter((s) => s !== scope));
}

/** The permission checkboxes of an API key: the create form and "Edit permissions" show the same rows. */
export function ApiKeyPermissionRows({
  scopes,
  disabled,
  testIdPrefix,
  onChange,
}: {
  scopes: string[];
  disabled: boolean;
  testIdPrefix: string;
  onChange: (scopes: string[]) => void;
}) {
  const intl = useIntl();
  return (
    <>
      {MCP_PERMISSIONS.map((row) => {
        const held = row.locked || scopes.includes(row.scope);
        const requirementMissing =
          row.requires !== undefined && !row.locked &&
          MCP_PERMISSIONS.find((r) => r.scope === row.requires)?.locked !== true &&
          !scopes.includes(row.requires);
        return (
          <McpPermissionRow
            key={row.scope}
            label={intl.formatMessage({ id: row.labelId, defaultMessage: row.label })}
            hint={[
              intl.formatMessage({ id: row.keyHintId ?? row.hintId, defaultMessage: row.keyHint ?? row.hint }),
              row.keyNoteId ? intl.formatMessage({ id: row.keyNoteId, defaultMessage: row.keyNote }) : "",
            ].filter(Boolean).join(" ")}
            note={
              requirementMissing && row.requiresConsentNoteId
                ? intl.formatMessage({ id: row.requiresConsentNoteId, defaultMessage: row.requiresConsentNote })
                : undefined
            }
            checked={held}
            locked={row.locked}
            disabled={row.locked || disabled || (requirementMissing && !held)}
            testId={`${testIdPrefix}-${row.scope}`}
            onCheckedChange={(on) => onChange(toggledScopes(scopes, row.scope, on))}
          />
        );
      })}
    </>
  );
}
