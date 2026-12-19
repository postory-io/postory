import type { ReactNode } from "react";

interface SettingsSectionProps {
  title: ReactNode;
  description?: ReactNode;
  /** The section's own actions, right-aligned on the title row. */
  actions?: ReactNode;
  children: ReactNode;
  /** Extra classes on the content under the header. */
  contentClassName?: string;
}

/** Content inside SettingsWorkspace: its own heading, without a second page shell. */
export function SettingsSection({
  title,
  description,
  actions,
  children,
  contentClassName,
}: SettingsSectionProps) {
  const heading = (
    <div className="min-w-0">
      <h2 className="text-xl font-semibold tracking-tight">{title}</h2>
      {description && <div className="mt-1 text-sm text-muted-foreground">{description}</div>}
    </div>
  );
  return (
    <section className="min-w-0 space-y-6">
      {actions ? (
        <div className="flex flex-wrap items-start justify-between gap-3">
          {heading}
          <div className="shrink-0">{actions}</div>
        </div>
      ) : (
        heading
      )}
      <div className={contentClassName}>{children}</div>
    </section>
  );
}
