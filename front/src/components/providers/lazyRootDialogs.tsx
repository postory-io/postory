"use client";

import dynamic from "next/dynamic";

/**
 * The root providers' dialogs, each loaded (with rootDialogs, one chunk) on
 * its first render. A provider renders one only once it has opened
 * (useOpenedOnce): a closed dialog costs a page nothing.
 */
const load = () => import("./rootDialogs");

export const LimitReachedDialog = dynamic(() => load().then((m) => m.LimitReachedDialog), { ssr: false });
export const BuyCreditsDialog = dynamic(() => load().then((m) => m.BuyCreditsDialog), { ssr: false });
export const PlansDialog = dynamic(() => load().then((m) => m.PlansDialog), { ssr: false });
export const StartNowDialog = dynamic(() => load().then((m) => m.StartNowDialog), { ssr: false });
export const PlanChangeDialog = dynamic(() => load().then((m) => m.PlanChangeDialog), { ssr: false });
export const XReauthDialogs = dynamic(() => load().then((m) => m.XReauthDialogs), { ssr: false });
export const ReconnectDialog = dynamic(() => load().then((m) => m.ReconnectDialog), { ssr: false });
export const SocialAccountConflictModal = dynamic(() => load().then((m) => m.SocialAccountConflictModal), {
  ssr: false,
});
export const PublishBatchResultsDialog = dynamic(() => load().then((m) => m.PublishBatchResultsDialog), {
  ssr: false,
});
export const PublishFailuresDialog = dynamic(() => load().then((m) => m.PublishFailuresDialog), { ssr: false });
export const SubscriptionLoginDialog = dynamic(() => load().then((m) => m.SubscriptionLoginDialog), { ssr: false });
/**
 * The failed-publishes button and the publish dialogs' host: its own chunk,
 * WITHOUT the full sheet. The button stays mounted on every page once a
 * publish failed, so it must not pull rootDialogs (and app-utilities.css)
 * onto a public page; it renders each dialog only once opened.
 */
export const PublishingDialogs = dynamic(
  () => import("@/components/post/publishing/PublishingDialogs").then((m) => m.PublishingDialogs),
  { ssr: false },
);
