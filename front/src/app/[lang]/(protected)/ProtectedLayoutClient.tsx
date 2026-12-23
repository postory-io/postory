"use client";

import { usePathname } from "@/lib/i18n/usePathname";

import { AppDocumentTitle } from "@/components/layout/AppDocumentTitle";
import { AppShell } from "@/components/layout/AppShell";
import { OpenInChatHost } from "@/components/post/open-in-chat/OpenInChatHost";
import { useCaptureIntake } from "@/components/start/capture/useCaptureIntake";
import { isAgentRoute, isStudioSessionRoute } from "@/components/studio/agentRoutes";
import { ChatPanel } from "@/components/studio/panel/ChatPanel";
import { useVerificationHold } from "@/hooks/useVerificationHold";

interface ProtectedLayoutClientProps {
  children: React.ReactNode;
}

export function ProtectedLayoutClient({ children }: ProtectedLayoutClientProps) {
  const pathname = usePathname();
  // "Share to Postory" from Chrome: out of /app's URL on the first load, before
  // the shell waits for the user or sends a signed-out visitor to /login.
  useCaptureIntake(pathname);

  // The agent's routes (the start page, a session) pin the
  // viewport height and sit in the chat panel. The panel mounts HERE, around
  // all of them, so one instance survives `/app` → `/studio/<id>`: a first
  // prompt never remounts the list.
  const agent = isAgentRoute(pathname);

  // The calendar draws its own hour and column rules; the ground grid crossing them reads as a mess.
  // The start page has its own hero light and no grid behind it.
  const isCalendar = pathname === "/calendar" || pathname?.startsWith("/calendar/") === true;
  const groundGrid = !isCalendar && pathname !== "/app";
  const title = <AppDocumentTitle />;

  // Every API behind these pages refuses an unverified email (401 'Email not
  // verified', get_current_active_user), so their pages would only fail. One gate
  // here, not page by page: /app (its attention strip's verify row) handles an
  // unverified user itself; a Studio session does not —
  // its every read is refused, so it is held too. /settings holds the same way.
  const heldForVerification = useVerificationHold(!agent || isStudioSessionRoute(pathname));

  return (
    // A chat session's own header row is the card's top from md: no shell bar above it.
    <AppShell fullBleed={agent} groundGrid={groundGrid} topBarPhoneOnly={isStudioSessionRoute(pathname)} bannerPinned={isCalendar}>
      {title}
      <OpenInChatHost />
      {heldForVerification ? null : agent ? <ChatPanel>{children}</ChatPanel> : children}
    </AppShell>
  );
}
