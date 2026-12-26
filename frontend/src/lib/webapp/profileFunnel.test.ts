import { afterEach, describe, expect, it, vi } from "vitest";
import {
  destroyOnboardingSignals,
  initOnboardingSignals,
  reportInstallInteraction,
  reportOnboardingAction,
  resetOnboardingAuth,
  setOnboardingAuthenticated,
  setProfileFunnelSink,
} from "./onboardingSignals";
import { createProfileFunnelReporter, mapProfileFunnelEvent } from "./profileFunnel";
import { createApiClient, type ApiClient } from "./publicApi";

describe("profileFunnel", () => {
  afterEach(() => {
    destroyOnboardingSignals();
    vi.restoreAllMocks();
  });

  it("maps allowlisted authenticated onboarding actions and drops guest/public events", () => {
    expect(mapProfileFunnelEvent("trial_offer_viewed", "home", "app")).toEqual({
      action: "trial_offer_viewed",
      screen: "home",
    });
    expect(mapProfileFunnelEvent("trial_clicked", "home", "app")).toEqual({
      action: "trial_clicked",
      screen: "home",
    });
    expect(mapProfileFunnelEvent("setup_started", "install", "app")).toEqual({
      action: "setup_started",
      screen: "install",
    });
    expect(mapProfileFunnelEvent("connect_opened", "home", "app")).toEqual({
      action: "connect_opened",
      screen: "home",
    });
    expect(mapProfileFunnelEvent("external_opened", "install", "app")).toEqual({
      action: "app_download_click",
      screen: "install",
    });
    expect(mapProfileFunnelEvent("app_opened", "install", "app")).toEqual({
      action: "subscription_import_click",
      screen: "install",
    });
    expect(mapProfileFunnelEvent("text_copied", "install", "app")).toEqual({
      action: "subscription_link_copy",
      screen: "install",
    });
    expect(mapProfileFunnelEvent("share_opened", "install", "app")).toEqual({
      action: "install_guide_share",
      screen: "install",
    });

    expect(mapProfileFunnelEvent("external_opened", "public_install", "public")).toBeNull();
    expect(mapProfileFunnelEvent("external_opened", "home", "app")).toBeNull();
    expect(mapProfileFunnelEvent("login_viewed", "login", "guest")).toBeNull();
    expect(mapProfileFunnelEvent("trial_activated", "trial", "app")).toBeNull();
  });

  it("sends authenticated funnel milestones even when third-party descriptors are disabled", () => {
    const apiMock = vi.fn().mockResolvedValue({ ok: true });
    const reporter = createProfileFunnelReporter(apiMock as unknown as ApiClient["api"]);

    initOnboardingSignals([], null);
    setProfileFunnelSink(reporter);

    // Unauthenticated actions must not be sent.
    reportOnboardingAction("trial_offer_viewed", "home", "app");
    expect(apiMock).not.toHaveBeenCalled();

    setOnboardingAuthenticated();
    reportOnboardingAction("trial_offer_viewed", "home", "app");
    reportOnboardingAction("trial_offer_viewed", "home", "app");
    reportOnboardingAction("trial_clicked", "home", "app");
    reportOnboardingAction("trial_clicked", "home", "app");
    reportOnboardingAction("setup_started", "home", "app");
    reportOnboardingAction("setup_started", "install", "app");
    reportInstallInteraction("download", "install", "app");
    reportInstallInteraction("import", "install", "app");
    reportInstallInteraction("copy", "install", "app");
    reportInstallInteraction("share", "install", "app");

    expect(
      apiMock.mock.calls.map(([path, opts]) => [
        path,
        JSON.parse(String(opts?.body)),
        opts?.keepalive,
        opts?.background,
      ])
    ).toEqual([
      ["/funnel/events", { action: "trial_offer_viewed", screen: "home" }, true, true],
      ["/funnel/events", { action: "trial_clicked", screen: "home" }, true, true],
      ["/funnel/events", { action: "trial_clicked", screen: "home" }, true, true],
      ["/funnel/events", { action: "setup_started", screen: "home" }, true, true],
      ["/funnel/events", { action: "app_download_click", screen: "install" }, true, true],
      ["/funnel/events", { action: "subscription_import_click", screen: "install" }, true, true],
      ["/funnel/events", { action: "subscription_link_copy", screen: "install" }, true, true],
      ["/funnel/events", { action: "install_guide_share", screen: "install" }, true, true],
    ]);

    // Logout resets per-session dedupe for the next account.
    apiMock.mockClear();
    resetOnboardingAuth();
    setOnboardingAuthenticated();
    reportOnboardingAction("trial_offer_viewed", "home", "app");
    expect(apiMock).toHaveBeenCalledTimes(1);
  });

  it("swallows API errors silently", () => {
    const apiMock = vi.fn().mockRejectedValue(new Error("offline"));
    const reporter = createProfileFunnelReporter(apiMock as unknown as ApiClient["api"]);
    expect(() => reporter.report("trial_clicked", "home", "app")).not.toThrow();
  });

  it("does not trigger onUnauthorized or onMaintenance on 401/503 background funnel posts", async () => {
    const onUnauthorized = vi.fn();
    const onMaintenance = vi.fn();
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: false, error: "unauthorized" }), { status: 401 })
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: false, error: "maintenance" }), { status: 503 })
      );
    vi.stubGlobal("fetch", fetchMock);

    const client = createApiClient({
      getAuthToken: () => "session-token",
      onUnauthorized,
      onMaintenance,
    });
    const reporter = createProfileFunnelReporter(client.api);

    reporter.report("trial_clicked", "home", "app");
    reporter.report("trial_clicked", "home", "app");
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await Promise.resolve();

    expect(onUnauthorized).not.toHaveBeenCalled();
    expect(onMaintenance).not.toHaveBeenCalled();
    const [, firstInit] = fetchMock.mock.calls[0];
    expect(firstInit?.keepalive).toBe(true);
    expect("background" in (firstInit ?? {})).toBe(false);
    vi.unstubAllGlobals();
  });
});
