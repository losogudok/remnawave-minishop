import type { components } from "../api/openapi.generated";
import type { ApiClient } from "./publicApi";
import type { OnboardingSignalAction, OnboardingSignalScreen } from "./onboardingSignalTypes";
import type { OnboardingSignalSurface, ProfileFunnelSink } from "./onboardingSignals";

export type ProfileFunnelPayload = components["schemas"]["WebAppFunnelEventPayload"];

type FunnelAction = ProfileFunnelPayload["action"];
type FunnelScreen = ProfileFunnelPayload["screen"];

const FUNNEL_SCREENS = new Set<string>([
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
]);

const ONCE_PER_SESSION_ACTIONS = new Set<FunnelAction>(["trial_offer_viewed", "setup_started"]);

function isFunnelScreen(screen: string): screen is FunnelScreen {
  return FUNNEL_SCREENS.has(screen);
}

/** Map an authenticated WebApp onboarding action to a backend profile funnel event. */
export function mapProfileFunnelEvent(
  action: Exclude<OnboardingSignalAction, "screen_viewed">,
  screen: OnboardingSignalScreen,
  surface: OnboardingSignalSurface
): ProfileFunnelPayload | null {
  if (surface !== "app" || !isFunnelScreen(screen)) return null;
  if (action === "trial_offer_viewed" && screen === "home") {
    return { action: "trial_offer_viewed", screen };
  }
  if (action === "trial_clicked" && screen === "home") {
    return { action: "trial_clicked", screen };
  }
  if (
    action === "setup_started" &&
    (screen === "home" || screen === "trial" || screen === "install")
  ) {
    return { action: "setup_started", screen };
  }
  if (action === "connect_opened") {
    return { action: "connect_opened", screen };
  }
  if (screen === "install") {
    if (action === "external_opened") {
      return { action: "app_download_click", screen };
    }
    if (action === "app_opened") {
      return { action: "subscription_import_click", screen };
    }
    if (action === "text_copied") {
      return { action: "subscription_link_copy", screen };
    }
    if (action === "share_opened") {
      return { action: "install_guide_share", screen };
    }
  }
  return null;
}

/** Create a best-effort first-party reporter for authenticated user profile funnel logs. */
export function createProfileFunnelReporter(api: ApiClient["api"]): ProfileFunnelSink {
  const reportedMilestones = new Set<FunnelAction>();

  return {
    report(action, screen, surface) {
      const payload = mapProfileFunnelEvent(action, screen, surface);
      if (!payload) return;
      if (ONCE_PER_SESSION_ACTIONS.has(payload.action)) {
        if (reportedMilestones.has(payload.action)) return;
        reportedMilestones.add(payload.action);
      }
      void api("/funnel/events", {
        method: "POST",
        body: JSON.stringify(payload),
        keepalive: true,
        background: true,
      }).catch(() => {
        // Funnel logging must never disrupt the user flow.
      });
    },
    reset() {
      reportedMilestones.clear();
    },
  };
}
