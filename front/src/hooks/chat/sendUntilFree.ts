import { ApiError } from "@/services/api";
import { sendMessage } from "@/services/sessions";
import { CHAT_GENERATING } from "@/components/chat/chatSendError";

/**
 * A send refused with `chat_generating` (the stopped run is still closing its turn,
 * or another tab's turn is ending) is sent again after these waits — nothing was
 * dispatched or saved by the refusal, so a resend can never double a turn.
 */
const GENERATING_RETRY_DELAYS_MS = [1000, 2000];

/** `sendMessage`, sent again while the chat answers `chat_generating`, then given up. */
export async function sendUntilFree(
  sessionId: string,
  request: Parameters<typeof sendMessage>[1],
): ReturnType<typeof sendMessage> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await sendMessage(sessionId, request);
    } catch (err) {
      const delay = GENERATING_RETRY_DELAYS_MS[attempt];
      if (delay === undefined || !(err instanceof ApiError && err.code === CHAT_GENERATING)) throw err;
      await new Promise(resolve => setTimeout(resolve, delay));
    }
  }
}
