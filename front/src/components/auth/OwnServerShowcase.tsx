"use client";

import { Fragment, type ReactNode } from "react";
import { useIntl } from "react-intl";

import { CopyButton } from "@/components/connectors/SettingSection";
import { HomeLoop } from "@/components/landing/home/HomeLoop";
import { NetworkRow } from "@/components/landing/home/HomeMarks";
import type { LoopMedia } from "@/components/landing/home/homeMedia";
import { useRegistrationStatus } from "@/hooks/useRegistrationStatus";

/** The server's own command that sets a new password (back/app/accounts.py, SELF_HOSTING.md). */
export const RESET_COMMAND = "docker compose exec back python -m app.accounts reset-password you@example.com";

const code = (text: string) => <code className="pa-own-code">{text}</code>;

/**
 * The left half of the sign-in pages on an own server (no public site before them):
 * whose server this is, the product at work (the landing's agent loop: one ask
 * becomes a week of drafts on the calendar), the networks it posts to, and how
 * signing in works here: the owner's setup code while the server has no owner
 * (the registration status says so), and the server's reset command.
 * Little text. Styles: `auth-frame.css` (`.pa-own`).
 */
export function OwnServerShowcase({ loop }: { loop?: LoopMedia }) {
  const intl = useIntl();
  const { needsOwnerCode } = useRegistrationStatus();
  return (
    <aside className="pa-show pa-own" data-testid="own-server-showcase">
      <div className="pa-show-in">
        <h2 className="pa-head-line">
          {intl.formatMessage({ id: "auth.own.headline_lead", defaultMessage: "Your own" })}{" "}
          <em>{intl.formatMessage({ id: "auth.own.headline_accent", defaultMessage: "Postory server." })}</em>
        </h2>
        <p className="pa-own-lede">
          {intl.formatMessage({
            id: "auth.own.lede",
            defaultMessage: "AI posts, images and videos, one calendar for all your networks, and your AI agents over MCP.",
          })}
        </p>

        {loop && (
          <div className="pa-own-loop">
            <HomeLoop
              media={loop}
              ratio="16/10"
              eager
              label={intl.formatMessage({
                id: "auth.own.loop_label",
                defaultMessage: "The Postory Agent plans next week’s posts from one message",
              })}
            />
          </div>
        )}

        <div className="pa-own-nets">
          <NetworkRow />
        </div>

        <section className="pa-own-how" aria-labelledby="pa-own-how-title">
          <h3 id="pa-own-how-title" className="pa-voices-hd">
            {intl.formatMessage({ id: "auth.own.how_title", defaultMessage: "How sign-in works here" })}
          </h3>
          <ul>
            {needsOwnerCode && <Step owner>
              <b>{intl.formatMessage({ id: "auth.own.owner_title", defaultMessage: "The owner signs up first" })}</b>
              <span>
                {intl.formatMessage(
                  {
                    id: "auth.own.owner_line",
                    defaultMessage: "With the setup code from {script}: {key} in {file}.",
                  },
                  { script: code("setup.sh"), key: code("OWNER_CODE"), file: code(".env") },
                )}
              </span>
            </Step>}
            <Step>
              <b>{intl.formatMessage({ id: "auth.own.reset_title", defaultMessage: "Reset a password on the server" })}</b>
              <span>
                {intl.formatMessage({ id: "auth.own.reset_line", defaultMessage: "It prints a new password:" })}
              </span>
              <span className="pa-own-cmd">
                {/* Each word whole: a wrap between words, never at the hyphen of "reset-password". */}
                <code>
                  {RESET_COMMAND.split(" ").map((word, i) => (
                    <Fragment key={i}>
                      {i ? " " : null}
                      <span className="whitespace-nowrap">{word}</span>
                    </Fragment>
                  ))}
                </code>
                <CopyButton value={RESET_COMMAND} />
              </span>
            </Step>
          </ul>
        </section>
      </div>
    </aside>
  );
}

function Step({ owner = false, children }: { owner?: boolean; children: ReactNode }) {
  return <li data-step={owner ? "owner" : "reset"}>{children}</li>;
}
