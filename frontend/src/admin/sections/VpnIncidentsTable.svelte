<script lang="ts">
  import { AdminBadge, AdminEmptyState, AdminTable } from "$components/patterns/admin/index.js";
  import { formatServerEndpoint, type VpnIncident } from "../../lib/admin/vpnBlocks";

  let {
    rows,
    at,
    fmtDate,
  }: {
    rows: VpnIncident[];
    at: (key: string, params?: Record<string, unknown>, fallback?: string) => string;
    fmtDate: (value: string) => string;
  } = $props();
</script>

{#if rows.length === 0}
  <AdminEmptyState tone="card"
    >{at("vpn_blocks_empty", {}, "No failures in this period")}</AdminEmptyState
  >
{:else}
  <AdminTable minWidth="740px" columnWidths={["27%", "26%", "11%", "11%", "25%"]}>
    <thead>
      <tr>
        <th>{at("vpn_blocks_col_server")}</th>
        <th>{at("vpn_blocks_assessment")}</th>
        <th>{at("vpn_blocks_col_users")}</th>
        <th>{at("vpn_blocks_col_reports")}</th>
        <th>{at("vpn_blocks_period")}</th>
      </tr>
    </thead>
    <tbody>
      {#each rows as row}
        <tr>
          <td data-label={at("vpn_blocks_col_server")}>
            <div class="admin-cell-wrap"
              >{formatServerEndpoint(row.server_address, row.server_port)}</div
            >
            <span class="admin-muted"
              >{[row.server_protocol, row.server_transport, row.server_security]
                .filter(Boolean)
                .join(" / ")}</span
            >
          </td>
          <td data-label={at("vpn_blocks_assessment")}>
            {#if row.classification === "node_offline"}
              <AdminBadge wrap variant="warning">{at("vpn_blocks_node_offline")}</AdminBadge>
            {:else if row.classification === "suspected_isp"}
              <AdminBadge wrap variant="danger"
                >{at("vpn_blocks_suspected")} · {row.suspected_asn}</AdminBadge
              >
            {:else}
              <AdminBadge wrap variant="muted">{at("vpn_blocks_unverified")}</AdminBadge>
            {/if}
          </td>
          <td data-label={at("vpn_blocks_col_users")}>{row.unique_users}</td>
          <td data-label={at("vpn_blocks_col_reports")}>{row.reports}</td>
          <td data-label={at("vpn_blocks_period")}>
            {fmtDate(row.started_at)}
            {#if row.last_seen_at !== row.started_at}
              <div class="admin-muted">{fmtDate(row.last_seen_at)}</div>
            {/if}
          </td>
        </tr>
      {/each}
    </tbody>
  </AdminTable>
{/if}
