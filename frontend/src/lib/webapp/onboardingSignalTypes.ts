const screens = [
  "login",
  "public_install",
  "home",
  "install",
  "trial",
  "invite",
  "partner",
  "devices",
  "support",
  "settings",
  "notifications",
  "payment_history",
  "security",
  "status",
  "extensions",
] as const;

const actions = [
  "screen_viewed",
  "connect_opened",
  "app_opened",
  "external_opened",
  "text_copied",
  "share_opened",
  "trial_offer_viewed",
  "trial_clicked",
  "trial_failed",
  "trial_activated",
  "setup_started",
  "login_viewed",
  "auth_started",
  "email_code_requested",
  "auth_failed",
  "auth_completed",
  "pwa_install_clicked",
  "pwa_install_prompt_accepted",
  "pwa_install_prompt_dismissed",
  "pwa_app_installed",
  "pwa_install_unconfirmed",
] as const;

export type OnboardingSignalScreen = (typeof screens)[number];
export type OnboardingSignalAction = (typeof actions)[number];
export const SCREENS: ReadonlySet<string> = new Set(screens);
export const ACTIONS: ReadonlySet<string> = new Set(actions);

const methods = [
  "telegram",
  "email",
  "password",
  "google",
  "yandex",
  "discord",
  "passkey",
  "qr",
] as const;
export type AuthMethod = (typeof methods)[number] | "other";
export type AuthFailureStage = "request" | "verify" | "provider" | "cancelled" | "timeout";

export function authMethod(provider: string): AuthMethod {
  return methods.find((method) => method === provider) ?? "other";
}
