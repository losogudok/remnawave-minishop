<script lang="ts">
  import { Download, Smartphone } from "$components/ui/icons.js";
  import Button from "$components/ui/button.svelte";
  import Card from "$components/ui/card.svelte";
  import {
    normalizedAndroidAppDownloadUrl,
    shouldShowAndroidAppDownload,
  } from "$lib/webapp/androidAppDownload.js";
  import type { OpenLinkAction, Translate } from "$lib/webapp/types.js";

  let {
    downloadUrl = null,
    telegramPlatform = "",
    openExternalLink,
    t,
  }: {
    downloadUrl?: string | null;
    telegramPlatform?: string;
    openExternalLink: OpenLinkAction;
    t: Translate;
  } = $props();

  const resolvedUrl = $derived(normalizedAndroidAppDownloadUrl(downloadUrl));
  const visible = $derived(shouldShowAndroidAppDownload(resolvedUrl, telegramPlatform));
</script>

{#if visible}
  <Card class="home-android-app-card" data-webapp-card="android-app-download">
    <div class="android-app-row">
      <div class="android-app-info">
        <span class="android-app-icon" aria-hidden="true">
          <Smartphone size={20} />
        </span>
        <div class="android-app-text">
          <h3>{t("wa_android_app_title", {}, "Android app")}</h3>
          <small>{t("wa_android_app_subtitle", {}, "Direct APK download — latest release")}</small>
        </div>
      </div>

      <Button
        type="button"
        size="sm"
        variant="default"
        data-webapp-action="android-app-download"
        onclick={() => resolvedUrl && openExternalLink(resolvedUrl)}
      >
        <Download size={15} />
        {t("wa_android_app_download_button", {}, "Download APK")}
      </Button>
    </div>
  </Card>
{/if}

<style>
  :global(section.home-android-app-card) {
    padding: 12px 14px;
  }
  .android-app-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }
  .android-app-info {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
    flex: 1 1 180px;
  }
  .android-app-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 34px;
    height: 34px;
    border-radius: 10px;
    background: color-mix(in srgb, var(--accent) 14%, transparent);
    color: var(--accent);
    flex: 0 0 auto;
  }
  .android-app-text {
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .android-app-text h3 {
    margin: 0;
    font-size: 15px;
    line-height: 1.25;
  }
  .android-app-text small {
    color: var(--muted);
    font-size: 12px;
    line-height: 1.3;
  }
</style>
