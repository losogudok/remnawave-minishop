<script lang="ts">
  import { Gift, Send } from "$components/ui/icons.js";
  import { AttentionDot } from "$components/ui/index.js";
  import Button from "$components/ui/button.svelte";
  import Card from "$components/ui/card.svelte";
  import { formatTrafficGb } from "$lib/webapp/formatters.js";
  import { reportOnboardingAction } from "$lib/webapp/onboardingSignals";
  import type { AppSettings, TermUnitLabel, Translate, VoidAction } from "$lib/webapp/types.js";

  let {
    appSettings,
    trialOfferAvailable,
    trialBusy,
    activateTrial,
    linkTelegramBusy,
    linkTelegramAndActivateTrial,
    goSecurity,
    termUnitLabel,
    t,
  }: {
    appSettings: AppSettings;
    trialOfferAvailable: boolean;
    trialBusy: boolean;
    activateTrial: VoidAction;
    linkTelegramBusy: boolean;
    linkTelegramAndActivateTrial: VoidAction;
    goSecurity: VoidAction;
    termUnitLabel: TermUnitLabel;
    t: Translate;
  } = $props();

  const free = $derived(trialOfferAvailable && !appSettings.trial_payment_enabled);
  const telegramRequired = $derived(appSettings.trial_block_reason === "disposable_email");
  const days = $derived(Number(appSettings.trial_duration_days || 0));
  const limit = $derived(Number(appSettings.trial_traffic_limit_gb || 0));
  const duration = $derived(
    t("wa_sub_term_value_unit", { value: days, unit: termUnitLabel(days, "day") })
  );
  const traffic = $derived(limit > 0 ? formatTrafficGb(limit) : t("wa_unlimited_traffic"));

  $effect(() => {
    if (free) reportOnboardingAction("trial_offer_viewed", "home", "app");
  });

  function startTrial() {
    if (trialBusy) return;
    if (free) reportOnboardingAction("trial_clicked", "home", "app");
    activateTrial();
  }
</script>

<Card class="trial-card trial-offer-card">
  {#if free}
    <div class="trial-card-head free-trial">
      <Gift size={24} />
      <span>
        <strong>{t("wa_trial_free_title", { duration })}</strong>
        <small>{t("wa_trial_free_details", { traffic })}</small>
      </span>
    </div>
  {:else}
    <div class="trial-card-head">
      <Gift size={22} />
      <span>
        <strong>
          {trialOfferAvailable
            ? t("wa_trial_offer_title")
            : telegramRequired
              ? t("wa_trial_telegram_required_title")
              : t("wa_trial_oauth_required_title")}
        </strong>
        <small>{t("wa_trial_title")}</small>
      </span>
    </div>
    <p class="trial-card-description">
      {trialOfferAvailable
        ? t("wa_trial_offer_paid_description", { duration, traffic })
        : telegramRequired
          ? t("wa_trial_telegram_required_description", { duration, traffic })
          : t("wa_trial_oauth_required_description", { duration, traffic })}
    </p>
    <div class="trial-card-facts">
      <span><small>{t("wa_trial_duration_label")}</small><strong>{duration}</strong></span>
      <span><small>{t("wa_trial_download_traffic_label")}</small><strong>{traffic}</strong></span>
    </div>
  {/if}

  {#if trialOfferAvailable}
    <Button class="wide trial-card-action" onclick={startTrial} disabled={trialBusy}>
      <Gift size={18} />
      {free ? t("wa_trial_try_free") : t("wa_trial_pay_and_activate")}
    </Button>
  {:else if telegramRequired}
    <Button
      class="wide trial-card-action settings-telegram-link-btn attention-wrap"
      variant="telegram"
      onclick={linkTelegramAndActivateTrial}
      disabled={linkTelegramBusy || trialBusy}
    >
      <AttentionDot />
      <Send size={18} />
      {t("wa_trial_link_telegram_and_activate")}
    </Button>
  {:else}
    <Button class="wide trial-card-action attention-wrap" onclick={goSecurity}>
      <AttentionDot />
      {t("wa_trial_choose_oauth_provider")}
    </Button>
  {/if}
</Card>

<style>
  .free-trial strong {
    font-size: 18px;
    line-height: 1.25;
  }
  .free-trial small {
    font-size: 13px;
    line-height: 1.45;
  }
  .free-trial span {
    gap: 5px;
    overflow-wrap: anywhere;
  }
</style>
