import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

const locales = {
  ru: JSON.parse(readFileSync("../locales/ru.json", "utf8")),
  en: JSON.parse(readFileSync("../locales/en.json", "utf8")),
};
const adapter = readFileSync("../backend/bot/plugins/builtin/ga4funnel/signals.mjs", "utf8");
const frame = readFileSync("../backend/bot/plugins/builtin/ga4funnel/frame.mjs", "utf8");

for (const width of [390, 1440]) {
  test(`email login, trial retry and VPN setup funnel at ${width}px`, async ({
    page,
  }, testInfo) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.setViewportSize({ width, height: 844 });
    const config = {
      authProviders: ["email", "google"],
      emailAuthEnabled: true,
      language: "ru",
      languages: [
        { code: "ru", label: "Русский", flag: "🇷🇺", base: true },
        { code: "en", label: "English", flag: "🇬🇧", base: true },
      ],
      compactHomeEnabled: width === 390,
      loginTrial: { days: 3, traffic_gb: 50 },
      onboardingSignals: [
        { owner: "ga4funnel", id: "web", entry: "/api/plugins/ga4funnel/signals.mjs" },
      ],
    };
    let attempts = 0;
    let connected = false;
    const binds: unknown[] = [];
    const events: { name: string; params: Record<string, string> }[] = [];
    await page.exposeFunction("recordTestEvent", (name: string, params: Record<string, string>) => {
      events.push({ name, params });
    });
    await page.route("**/demo/runtime/**", async (route) => {
      if (route.request().resourceType() !== "document") return route.continue();
      const response = await route.fetch();
      const body = (await response.text()).replace(
        "</head>",
        `<script id="webapp-config" type="application/json">${JSON.stringify(config)}</script>
        <script id="i18n" type="application/json">${JSON.stringify(locales)}</script></head>`
      );
      await route.fulfill({ response, body });
    });
    await page.route("**/api/**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/signals.mjs"))
        return route.fulfill({ contentType: "application/javascript", body: adapter });
      if (path.endsWith("/frame.mjs"))
        return route.fulfill({ contentType: "application/javascript", body: frame });
      if (path.endsWith("/frame"))
        return route.fulfill({
          contentType: "text/html",
          body: '<script>window.gtag=(cmd,name,params)=>{ if(cmd==="event") window.recordTestEvent(name,params) }</script><script type="module" src="/api/plugins/ga4funnel/frame.mjs"></script>',
        });
      if (path.endsWith("/ga4funnel/config"))
        return route.fulfill({ json: { ok: true, enabled: true, measurement_id: "G-TEST1234" } });
      if (path.startsWith("/api/i18n")) return route.fulfill({ json: { ok: true, i18n: locales } });
      if (path.endsWith("/auth/email/verify")) {
        return route.fulfill({
          json:
            route.request().postDataJSON().code === "654321"
              ? { ok: true, csrf_token: "test-csrf" }
              : { ok: false, error: "invalid_code" },
        });
      }
      if (path.endsWith("/ga4funnel/bind")) {
        binds.push(route.request().postDataJSON());
        return route.fulfill({ json: { ok: true } });
      }
      if (path === "/api/extensions/runtime")
        return route.fulfill({ json: { ok: true, plugins: [] } });
      if (path === "/api/gifts")
        return route.fulfill({ json: { ok: true, enabled: false, gifts: [] } });
      if (path === "/api/trial/captcha")
        return route.fulfill({ json: { ok: true, required: false } });
      if (path === "/api/trial/activate") {
        attempts++;
        return route.fulfill({
          json:
            attempts === 1
              ? { ok: false, error: "private-test-error" }
              : { ok: true, activated: true, days: 3, traffic_gb: 50 },
        });
      }
      if (path === "/api/subscription-guides") {
        return route.fulfill({
          json: {
            ok: true,
            enabled: true,
            config: {
              platforms: {
                android: { displayName: "Android", apps: [{ name: "VPN client", blocks: [] }] },
              },
            },
          },
        });
      }
      if (path === "/api/me")
        return route.fulfill({
          json: {
            ok: true,
            user: { id: 42, language_code: "en", is_admin: false },
            settings: {
              trial_enabled: true,
              trial_available: attempts < 2,
              trial_duration_days: 3,
              trial_traffic_limit_gb: 50,
              subscription_guides_enabled: true,
            },
            subscription: {
              active: attempts >= 2,
              days_left: attempts >= 2 ? 3 : 0,
              has_connected_to_vpn: connected,
              connect_url: "https://example.test/private-link",
            },
            plans: [],
            payment_methods: [],
            referral: {},
          },
        });
      return route.fulfill({ json: { ok: true, authenticated: false } });
    });
    await page.route("https://www.googletagmanager.com/**", (route) => route.abort());
    await page.goto("/demo/runtime/login?theme_preview=dark");
    const intro = page.locator(".auth-intro");
    await expect(intro).toContainText("3 дня — 50 ГБ");
    await expect.poll(() => events.filter((e) => e.name === "login_view").length).toBe(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width
    );
    const language = page.locator(".auth-language-trigger");
    await language.click();
    await page.locator(".auth-language-content").getByText("English").click();
    await expect(intro).toContainText("3 days with 50 GB");
    await page.locator('input[type="email"]').fill("private@example.com");
    await page.locator('input[type="email"]').press("Enter");
    await page.locator('input[autocomplete="one-time-code"]').fill("123456");
    await expect
      .poll(() => events.map((e) => e.name).filter((name) => name !== "page_view"))
      .toEqual(["login_view", "auth_started", "email_code_requested", "auth_failed"]);
    expect(events.at(-1)?.params).toMatchObject({ method: "email", failure_stage: "verify" });
    expect(binds).toHaveLength(0);
    await page.evaluate(() => {
      document.cookie = "_ga=GA1.1.111.222; path=/";
      document.cookie = "_ga_TEST1234=GS2.1.s1764800555$o1; path=/";
    });
    await page.locator('input[autocomplete="one-time-code"]').fill("654321");
    await expect
      .poll(() => events.filter((e) => e.name === "login").map((e) => e.params.method))
      .toEqual(["email"]);
    await expect.poll(() => binds).toEqual([{ client_id: "111.222", session_id: "1764800555" }]);
    await page.evaluate(() => window.dispatchEvent(new Event("online")));
    await expect(intro).toBeHidden();
    expect(binds).toHaveLength(1);
    expect(events.filter((e) => e.name === "login")).toHaveLength(1);
    expect(events.filter((e) => e.name === "sign_up")).toHaveLength(0);
    const offer = page.locator(".trial-offer-card");
    await expect(offer).toContainText("Free VPN for 3 days");
    await expect(offer).toContainText("50 GB included. No card required.");
    await expect(page.locator(".sub-status-inactive, .home-compact-summary-inactive")).toHaveCount(
      0
    );
    const start = offer.getByRole("button", { name: locales.en.wa_trial_try_free });
    await expect(start).toBeInViewport();
    await expect(
      page.getByRole("button", { name: locales.en.wa_pay_full_subscription })
    ).toHaveClass(/btn-secondary/);
    await expect(start).toHaveClass(/btn-primary/);
    await expect.poll(() => events.filter((e) => e.name === "trial_offer_viewed").length).toBe(1);
    await page.screenshot({ path: testInfo.outputPath("offer.png"), animations: "disabled" });
    await start.click();
    await expect.poll(() => events.filter((e) => e.name === "trial_failed").length).toBe(1);
    await start.click();
    const dialog = page.locator(".webapp-activation-success-dialog");
    await expect(dialog).toBeVisible();
    await expect(offer).toHaveCount(0);
    expect(events.some((e) => e.name === "setup_started")).toBe(false);
    await page.screenshot({ path: testInfo.outputPath("activated.png"), animations: "disabled" });
    await dialog.getByRole("button", { name: locales.en.wa_activation_setup_vpn }).click();
    await expect(page.locator(".install-layout")).toBeVisible();
    await expect
      .poll(() => events.map((e) => e.name).filter((name) => /^(trial_|setup_|vpn_)/.test(name)))
      .toEqual([
        "trial_offer_viewed",
        "trial_clicked",
        "trial_failed",
        "trial_clicked",
        "setup_started",
      ]);
    expect(events.find((e) => e.name === "setup_started")?.params).toMatchObject({
      screen: "install",
      surface: "app",
    });
    const confirmation = page.getByText(locales.en.wa_install_connection_confirmed);
    await expect(confirmation).toBeHidden();
    await expect(page.locator(".install-platform-trigger")).toBeVisible();
    await page.locator(".install-platform-trigger").click();
    await expect(page.locator(".install-platform-content")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.locator(".install-platform-content")).toBeHidden();
    connected = true;
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await expect(confirmation).toBeVisible();
    expect(events.some((e) => e.name === "vpn_first_connected")).toBe(false);
    expect(errors).toEqual([]);
    expect(JSON.stringify(events)).not.toMatch(/private|123456|654321|test-csrf|theme_preview/);
  });
}
