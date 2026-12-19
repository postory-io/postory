"use client";

import { useIntl } from "react-intl";

import { ChatInput } from "@/components/chat/ChatInput";
import { ComposerToolConnectorsContext } from "@/components/chat/composer/composerToolConnectors";
import { cn } from "@/lib/utils";
import type { ConnectorResponse } from "@/types/connector";

import { CaptureNotice, CaptureSource } from "./capture/CaptureSource";
import type { StartComposerController } from "./useStartComposer";

const NO_CONNECTORS: ConnectorResponse[] = [];

interface StartComposerProps {
  composer: Omit<StartComposerController, "composerRef">;
  /** The box the composer's field is found in, to focus a seeded prompt. */
  boxRef: React.RefObject<HTMLDivElement | null>;
  className?: string;
  /** Floating at the bottom: keep the source notice in the hero. */
  compact?: boolean;
}

/**
 * The start page's one composer, big in the hero (and floating at the bottom
 * once that has scrolled away): the chat's own `ChatInput` (accounts, format,
 * model, skills, elements) with no mode to choose.
 */
export function StartComposer({ composer, boxRef, className, compact = false }: StartComposerProps) {
  const intl = useIntl();
  const { capture, notice, dismissNotice } = composer.capture;
  return (
    // A source shared from Chrome waiting for Send: its instruction stays out of
    // session replay and autocapture with it (`ph-mask ph-no-capture`).
    <div ref={boxRef} className={cn(className, capture && "ph-mask ph-no-capture")} data-testid="start-composer">
      {notice && !compact && <CaptureNotice text={notice} onDismiss={dismissNotice} />}
      <ComposerToolConnectorsContext.Provider value={composer.toolConnectors}>
      <ChatInput
        {...composer.chatInputState}
        header={capture ? <CaptureSource capture={capture} onRemove={composer.removeCapture} compact={compact} /> : undefined}
        onSubmit={composer.submit}
        placeholder={intl.formatMessage({
          id: "start.composer.placeholder",
          defaultMessage: "Ask Postory to create a post, turn text or a link into one, make images, schedule…",
        })}
        requireMessage
        connectors={composer.connectors ?? NO_CONNECTORS}
        attachments={composer.attachments}
        imageSettings={composer.imageSettings}
        sendBlockedReason={composer.sendBlockedReason}
        unsent={composer.unsent}
      />
      </ComposerToolConnectorsContext.Provider>
      {composer.error && (
        <div className="mt-2 flex flex-wrap items-start gap-2">
          <p
            role="alert"
            data-testid="start-composer-error"
            className="min-w-0 flex-1 rounded-[12px] border border-destructive/50 bg-destructive/10 px-3 py-1 text-sm text-block-text"
          >
            {composer.error}
          </p>
        </div>
      )}
    </div>
  );
}
