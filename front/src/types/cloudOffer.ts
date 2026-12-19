/**
 * `cloud_offer` of `GET /api/networks` (`back/app/schemas/networks.py` CloudOffer): in a copy people run
 * themselves, for a user not linked to Postory Cloud, the networks it has no app for that linking would let them
 * connect. Written by hand until the generated types carry it.
 */
export interface CloudOffer {
  /** Platform ids, in the registry's order. */
  networks: string[];
  /** The days of the trial a new Postory Cloud account starts with, as the cloud says; null: none to tell. */
  trial_days: number | null;
  /** Settings → Postory Cloud of this copy. */
  settings_url: string;
}
