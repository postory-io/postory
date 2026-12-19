export interface NotificationPreferences {
  onboarding_enabled: boolean;
  digest_enabled: boolean;
  alerts_enabled: boolean;
  product_alerts_enabled: boolean;
  retention_enabled: boolean;
  news_enabled: boolean;
  telegram_enabled: boolean;
  /** False on a server that sends no letters: the email card is not shown. Missing counts as true. */
  mail_available?: boolean;
}
