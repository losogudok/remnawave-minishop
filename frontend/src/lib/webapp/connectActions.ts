import { reportOnboardingAction } from "./onboardingSignals";
import {
  activationConnectLink,
  connectLinkFromSubscription,
  trialConnectLink,
} from "./connectLinks.js";

type WebappRecord = Record<string, unknown>;

type ConnectActionDeps = {
  getPublicInstallSubscription: () => WebappRecord | null;
  getSubscription: () => WebappRecord | null;
  getTrialActivationResult: () => WebappRecord | null;
  openExternalLink: (url: string) => void;
  showToast: (message: unknown) => void;
  t: (key: string) => unknown;
};

export function createConnectActions({
  getPublicInstallSubscription,
  getSubscription,
  getTrialActivationResult,
  openExternalLink,
  showToast,
  t,
}: ConnectActionDeps) {
  function openResolvedConnectLink(url: string, screen?: "home" | "trial") {
    if (!url) {
      showToast(t("wa_connect_link_unavailable"));
      return false;
    }
    openExternalLink(url);
    if (screen) reportOnboardingAction("setup_started", screen, "app");
    return true;
  }

  function openConnectLink() {
    return openResolvedConnectLink(connectLinkFromSubscription(getSubscription()), "home");
  }

  function openPublicConnectLink() {
    return openResolvedConnectLink(connectLinkFromSubscription(getPublicInstallSubscription()));
  }

  function openTrialConnectLink() {
    return openResolvedConnectLink(
      trialConnectLink(getTrialActivationResult(), getSubscription()),
      "trial"
    );
  }

  function openActivationConnectLink() {
    return openResolvedConnectLink(
      activationConnectLink(getSubscription(), getTrialActivationResult()),
      "home"
    );
  }

  return {
    openActivationConnectLink,
    openConnectLink,
    openPublicConnectLink,
    openResolvedConnectLink,
    openTrialConnectLink,
  };
}
