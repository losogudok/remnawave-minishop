import { describe, expect, it, vi } from "vitest";

import { reportOnboardingAction } from "./onboardingSignals";
import { createConnectActions } from "./connectActions.js";
vi.mock("./onboardingSignals", () => ({ reportOnboardingAction: vi.fn() }));

type TestOverrides = { [key: string]: Record<string, unknown> | undefined };

function makeActions(overrides: TestOverrides = {}) {
  const state = {
    publicInstallSubscription: { connect_url: "https://example.test/public" },
    subscription: { connect_url: "https://example.test/subscription" },
    trialActivationResult: { connect_url: "https://example.test/trial" },
    ...overrides.state,
  };
  const deps = {
    getPublicInstallSubscription: () => state.publicInstallSubscription,
    getSubscription: () => state.subscription,
    getTrialActivationResult: () => state.trialActivationResult,
    openExternalLink: vi.fn(),
    showToast: vi.fn(),
    t: vi.fn((key: string) => key),
    ...overrides.deps,
  };
  return { actions: createConnectActions(deps), deps, state };
}

describe("createConnectActions", () => {
  it("tracks setup only for resolved account links, without passing the link", () => {
    vi.mocked(reportOnboardingAction).mockClear();
    const { actions } = makeActions();
    const missing = makeActions({ state: { subscription: null, trialActivationResult: null } });
    actions.openPublicConnectLink();
    missing.actions.openActivationConnectLink();
    expect(reportOnboardingAction).not.toHaveBeenCalled();
    actions.openActivationConnectLink();
    actions.openConnectLink();
    actions.openTrialConnectLink();
    expect(vi.mocked(reportOnboardingAction).mock.calls).toEqual([
      ["setup_started", "home", "app"],
      ["setup_started", "home", "app"],
      ["setup_started", "trial", "app"],
    ]);
  });

  it("opens resolved connect links and reports unavailable links", () => {
    const { actions, deps } = makeActions();

    expect(actions.openResolvedConnectLink("https://example.test/config")).toBe(true);
    expect(actions.openResolvedConnectLink("")).toBe(false);

    expect(deps.openExternalLink).toHaveBeenCalledWith("https://example.test/config");
    expect(deps.showToast).toHaveBeenCalledWith("wa_connect_link_unavailable");
  });

  it("opens the current subscription link", () => {
    const { actions, deps } = makeActions();

    expect(actions.openConnectLink()).toBe(true);

    expect(deps.openExternalLink).toHaveBeenCalledWith("https://example.test/subscription");
  });

  it("opens public install links from the public subscription", () => {
    const { actions, deps } = makeActions();

    expect(actions.openPublicConnectLink()).toBe(true);

    expect(deps.openExternalLink).toHaveBeenCalledWith("https://example.test/public");
  });

  it("prefers trial links for trial connect actions", () => {
    const { actions, deps } = makeActions();

    expect(actions.openTrialConnectLink()).toBe(true);

    expect(deps.openExternalLink).toHaveBeenCalledWith("https://example.test/trial");
  });

  it("prefers active subscription links for activation dialogs", () => {
    const { actions, deps } = makeActions();

    expect(actions.openActivationConnectLink()).toBe(true);

    expect(deps.openExternalLink).toHaveBeenCalledWith("https://example.test/subscription");
  });
});
