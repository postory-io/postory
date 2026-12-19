/**
 * What a free posting slot's click carries to the composer: its exact instant
 * (an autumn repeated hour too) and the accounts it is free on — a sole one is
 * preselected (the composer's own `filterConnectionId`), among several the
 * user picks.
 */
export interface AddPostSlot {
  at: string;
  connectionIds: string[];
}
