import { render } from "svelte/server";
import { describe, expect, it } from "vitest";
import { createI18n } from "$lib/webapp/i18n";
import en from "../../../locales/en.json";
import ru from "../../../locales/ru.json";
import HomeTrialOffer from "./HomeTrialOffer.svelte";

const noop = () => {};
function offer(available: boolean, paid: boolean, reason = "", limit = 0) {
  const { t } = createI18n({ messages: { en, ru }, defaultLang: "en" });
  return render(HomeTrialOffer, {
    props: {
      appSettings: {
        trial_duration_days: 7,
        trial_traffic_limit_gb: limit,
        trial_payment_enabled: paid,
        trial_block_reason: reason,
      },
      trialOfferAvailable: available,
      trialBusy: false,
      activateTrial: noop,
      linkTelegramBusy: false,
      linkTelegramAndActivateTrial: noop,
      goSecurity: noop,
      termUnitLabel: () => "days",
      t,
    },
  }).body;
}

describe("home trial offer", () => {
  it("uses configured terms for limited and unlimited free access", () => {
    expect(offer(true, false)).toContain("Free VPN for 7 days");
    expect(offer(true, false)).toContain("Unlimited traffic");
    expect(offer(true, false, "", 12.5)).toContain("12.5 GB");
  });

  it("keeps payment and account linking distinct from the free offer", () => {
    for (const [html, label] of [
      [offer(true, true), en.wa_trial_pay_and_activate],
      [offer(false, false, "disposable_email"), en.wa_trial_link_telegram_and_activate],
      [offer(false, false, "oauth_required"), en.wa_trial_choose_oauth_provider],
    ]) {
      expect(html).toContain(label);
      expect(html).not.toContain(en.wa_trial_try_free);
      expect(html).not.toContain("No card required");
    }
  });

  it("ships localized setup and trial copy", () => {
    for (const locale of [ru, en]) {
      expect(locale.wa_trial_free_title).toContain("{duration}");
      expect(locale.wa_trial_free_details).toContain("{traffic}");
      expect(locale.wa_activation_setup_vpn.trim()).toBeTruthy();
      expect(locale.wa_install_connection_confirmed.trim()).toBeTruthy();
    }
  });
});
