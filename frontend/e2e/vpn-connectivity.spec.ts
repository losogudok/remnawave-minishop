import { expect, test } from "@playwright/test";

for (const width of [1440, 390]) {
  test(`VPN incidents and filtered totals at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.emulateMedia({ colorScheme: "dark" });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.addInitScript(() => {
      type Api = (path: string, options?: RequestInit) => Promise<unknown>;
      type Bundle = { mount: (target: HTMLElement, props: { api: Api }) => unknown };
      let bundle: Bundle;
      Object.defineProperty(window, "SubscriptionWebAppAdmin", {
        configurable: true,
        get: () => bundle,
        set(value: Bundle) {
          const mount = value.mount;
          value.mount = (target, props) =>
            mount(target, {
              ...props,
              api: async (path, options) => {
                if (!path.includes("/diagnostics/vpn-blocks")) return props.api(path, options);
                const url = new URL(path, location.origin);
                const wifi = url.searchParams.get("network_transport") === "wifi";
                const time = "2026-12-18T00:19:00Z";
                const row = {
                  server_address: "vpn.example.com",
                  server_name: "auto-proxy-2",
                  server_port: 443,
                  server_protocol: "vless",
                  server_transport: "tcp",
                  server_security: "reality",
                  server_sni: "vpn.example.com",
                  network_transport: "wifi",
                  operator_name: "",
                  mcc_mnc: "",
                  client_asn: "AS123",
                  client_isp: "Example",
                  client_region: "",
                  client_country: "RU",
                  client_city: "",
                  reports: 2,
                  unique_users: 2,
                  last_seen_at: time,
                };
                if (url.pathname.endsWith("/summary")) {
                  const incidents = ["node_offline", "unverified", "suspected_isp"]
                    .slice(0, wifi ? 1 : 3)
                    .map((classification, index) => ({
                      ...row,
                      classification,
                      started_at: time,
                      suspected_asn: index === 2 ? "AS123" : "",
                    }));
                  return {
                    ok: true,
                    total_incidents: incidents.length,
                    incidents,
                    total_reports: wifi ? 2 : 6,
                    unique_users: 2,
                    unique_servers: 1,
                    unique_asns: 1,
                    suspected_incidents: wifi ? 0 : 1,
                    by_server: [row],
                    by_server_operator: [row],
                    by_operator: [row],
                  };
                }
                return {
                  ok: true,
                  total: wifi ? 2 : 6,
                  reports: [
                    {
                      ...row,
                      id: "sample",
                      user_id: 101,
                      created_at: time,
                      node_status: "offline",
                      failure_stage: "network_change",
                      failure_reason: "probe_timeout",
                    },
                  ],
                };
              },
            });
          bundle = value;
        },
      });
    });
    await page.goto("/demo/runtime/admin/vpn_blocks");
    const panel = page.getByRole("tabpanel", { name: /.+/ });
    await expect(panel.getByText("Причина неизвестна")).toBeVisible();
    await panel.scrollIntoViewIfNeeded();
    await expect(panel.getByText(/AS123/)).toBeVisible();
    await expect(panel.getByText("Узел отключён от панели")).toBeVisible();
    await expect(page.locator(".admin-kpi-tile-value")).toHaveText(["3", "1", "6", "2", "1", "1"]);
    for (const label of ["Период", "Триггер", "Сеть"]) {
      await page.getByRole("combobox", { name: label, exact: true }).click();
      await expect(page.locator("[role=listbox][data-state=open]")).toBeVisible();
      if (label === "Сеть") await page.getByRole("option", { name: "Wi-Fi" }).click();
      else await page.keyboard.press("Escape");
    }
    await expect(page.locator(".admin-kpi-tile-value")).toHaveText(["1", "0", "2", "2", "1", "1"]);
    await expect(panel.locator("tbody tr")).toHaveCount(1);
    for (const label of [/Сервер × Оператор/, /По серверам/, /По операторам/, /Инциденты/]) {
      await page.getByRole("tab", { name: label }).click();
      await expect(panel.locator("tbody tr")).toHaveCount(1);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width
      );
    }
    await page.getByRole("button", { name: "Сбросить", exact: true }).click();
    await expect(panel.locator("tbody tr")).toHaveCount(3);
    expect(errors).toEqual([]);
  });
}
