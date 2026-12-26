/**
 * A page whose whole body sits in a Suspense boundary (it reads the URL) is served as that boundary's fallback
 * alone: with none, a slow phone coming back from a network shows a blank screen until the scripts run.
 */
import { cleanup, screen } from "@testing-library/react";
import type { ReactElement, ReactNode } from "react";
import { afterEach, describe, expect, it } from "vitest";

import { renderWithProviders } from "@/test/render";
import GoogleBusinessCallback from "./[lang]/accounts/google_business/callback/page";
import MastodonCallback from "./[lang]/accounts/mastodon/callback/page";
import PinterestCallback from "./[lang]/accounts/pinterest/callback/page";
import SnapchatCallback from "./[lang]/accounts/snapchat/callback/page";
import TikTokCallback from "./[lang]/accounts/tiktok/callback/page";
import YouTubeCallback from "./[lang]/accounts/youtube/callback/page";
import McpApprovePage from "./[lang]/ai-apps/approve/page";
import XSignInCallback from "./[lang]/auth/x/callback/page";

describe("what the server sends for a page that reads the URL", () => {
  afterEach(cleanup);

  it.each([
    ["/auth/x/callback", XSignInCallback, "Signing you in with X..."],
    ["/accounts/mastodon/callback", MastodonCallback, "Connecting Mastodon…"],
    ["/accounts/pinterest/callback", PinterestCallback, "Connecting Pinterest…"],
    ["/accounts/snapchat/callback", SnapchatCallback, "Connecting Snapchat…"],
    ["/accounts/tiktok/callback", TikTokCallback, "Connecting TikTok…"],
    ["/accounts/youtube/callback", YouTubeCallback, "Connecting YouTube…"],
    ["/accounts/google_business/callback", GoogleBusinessCallback, /^Connecting Google Business/],
    ["/ai-apps/approve", McpApprovePage, "Review this AI app delivery"],
  ])("%s says what it is doing, never an empty screen", (_path, Page, text) => {
    const boundary = Page() as ReactElement<{ fallback?: ReactNode }>;
    renderWithProviders(<>{boundary.props.fallback}</>);
    expect(screen.getByText(text)).toBeInTheDocument();
  });
});
