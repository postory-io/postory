import type { ReactNode } from "react";

/**
 * The framed form block of the sign-in pages: a ruled header (display-face
 * title, a short line under it) over the form. Square, 1px rules, no shadow.
 * Styles: `auth-frame.css` (`.pa-panel`).
 */
export function AuthPanel({
  title,
  description,
  children,
  testId,
}: {
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  testId?: string;
}) {
  return (
    <section className="pa-panel" data-testid={testId}>
      <header>
        <div className="pa-title">{title}</div>
        {description ? <div className="pa-desc">{description}</div> : null}
      </header>
      <div className="pa-body">{children}</div>
    </section>
  );
}
