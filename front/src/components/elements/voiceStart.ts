/**
 * A voice Element made from a connector's speech names that voice in its text — "MiniMax voice English_CalmWoman" —
 * so a later chat finds the voices the user has and speaks in one again by its id ("…").
 * The agent writes the same
 * line from save_file's answer (back `library_save_file.saved_line`).
 */
export type ConnectorVoice = { connector: string; voice_id: string }

/** The new Element's name and text for a voice, or nothing without one. */
export function voiceStart(voice: ConnectorVoice | null | undefined): { name?: string; text?: string } {
  if (!voice?.voice_id) return {}
  const who = voice.connector?.trim()
  return {
    name: voice.voice_id.replace(/_/g, " ").slice(0, 80),
    text: `${who ? `${who} voice` : "Voice"} ${voice.voice_id}. `,
  }
}
