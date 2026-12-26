import { useIntl } from "react-intl";
import type { ConnectPermission } from "@/components/connectors/platformConnectConfig";

interface ConnectPermissionsListProps {
  /** Human name of the platform, used in the lead-in sentence. */
  platformLabel: string;
  permissions: ConnectPermission[];
}

/**
 * The "we request these permissions" block shown before any OAuth redirect.
 *
 * Rendered by the in-app connect drawer (`PlatformConnectModal`); the
 * sign-up-with-X consent sheet that once shared it is gone (`XAuthButton`).
 */
export function ConnectPermissionsList({
  platformLabel,
  permissions,
}: ConnectPermissionsListProps) {
  const intl = useIntl();
  return (
    <div className="space-y-2 text-sm text-muted-foreground">
      <p>
        {intl.formatMessage(
          {
            id: "connectors.drawer.permissions_lead",
            defaultMessage:
              "You'll be redirected to {platform} to authorize access. We request these permissions:",
          },
          { platform: platformLabel },
        )}
      </p>
      <ul className="list-disc list-inside space-y-1.5 pl-2 max-md:list-outside max-md:pl-5">
        {permissions.map((permission) => (
          <li key={permission.title.id}>
            <span className="font-medium text-foreground">
              {intl.formatMessage(permission.title)}
            </span>{" "}
            — {intl.formatMessage(permission.detail)}
          </li>
        ))}
      </ul>
    </div>
  );
}
