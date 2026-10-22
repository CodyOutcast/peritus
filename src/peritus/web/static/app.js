"use strict";
const connection = document.querySelector("#connection");
const updated = document.querySelector("#updated");
function showTime(value) {
  updated.dateTime = value;
  updated.textContent = new Date(value).toLocaleString("en-GB", {timeZone:"Asia/Shanghai",hour12:false}) + " CST";
}
showTime(updated.dateTime);
function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
async function refresh() {
  try {
    const response = await fetch("/api/status", {cache:"no-store",signal:AbortSignal.timeout(7000)});
    if (response.status === 401) { location.assign("/login"); return; }
    if (!response.ok) throw new Error("unavailable");
    const data = await response.json();
    for (const node of document.querySelectorAll("[data-count]")) node.textContent = data.counts[node.dataset.count];
    for (const node of document.querySelectorAll("[data-spend]")) node.textContent = Number(data.spend[node.dataset.spend]).toFixed(4);
    const readiness = data.data_readiness;
    const readinessState = document.querySelector("#data-readiness-state");
    if (readinessState && readiness) {
      readinessState.textContent = readiness.stale ? "STALE" : readiness.state.toUpperCase();
      document.querySelector("#accepted-dates").textContent = "Accepted full UTC dates: " + (readiness.accepted_dates.join(", ") || "None verified yet") + ".";
      document.querySelector("#development-dates").textContent = `14-day development data gate: ${readiness.development_data_ready ? "ready" : "waiting"}. Research requires passing engineering and operational gates plus deliberate operator enablement.`;
      document.querySelector("#audit-identity").textContent = "Audit " + (readiness.auditor_hash || "unavailable");
      const coverage = document.querySelector("#coverage-days");
      coverage.replaceChildren();
      for (const day of readiness.days) coverage.append(element("p", `${day.date} · ${day.rounds}/1440 rounds · ${day.audited} audited · ${day.missing_minutes} missing · archive ${day.archive_verified ? "verified" : "pending"} · ${(day.development_blockers || day.blockers).join(", ").replaceAll("_", " ") || "accepted"}`, "muted prose"));
      if (!readiness.days.length) coverage.append(element("p", "No coverage audit has reported yet.", "empty"));
      const monitor = data.services.find(service => service.name === "collection_monitor");
      const headroom = monitor?.details?.headroom;
      document.querySelector("#collection-headroom").textContent = headroom && !monitor.stale
        ? `RPC calls remaining: ${headroom.rpc_daily_remaining} today / ${headroom.rpc_monthly_remaining} this month. Disk: ${(headroom.disk_free_bytes / 1073741824).toFixed(1)} GiB free, ${(headroom.disk_reserve_bytes / 1073741824).toFixed(1)} GiB protected. UTC clock: ${headroom.clock_synchronized ? "synchronized" : "unavailable"}. Last recorded archived backup: ${headroom.backup_updated_at || "unavailable"}.`
        : "Resource, quota and backup headroom are unavailable or stale.";
    }
    const services = document.querySelector("#services");
    if (services) {
      services.replaceChildren();
      for (const service of data.services) {
        const row = element("article", undefined, "service");
        const description = element("div");
        description.append(element("h3", service.name), element("p", service.summary));
        row.append(description, element("span", service.stale ? "STALE" : service.state.toUpperCase(), service.stale ? "badge warning" : "badge"));
        services.append(row);
      }
    }
    const issues = document.querySelector("#issues");
    if (issues) {
      issues.replaceChildren();
      for (const issue of data.issues) {
        const row = element("article", undefined, "issue");
        const description = element("div");
        description.append(element("h3", issue.summary), element("p", issue.action), element("small", `${issue.attempts} recovery/check attempts`));
        row.append(element("span", issue.severity.toUpperCase(), "tag"), description);
        issues.append(row);
      }
      if (!data.issues.length) issues.append(element("p", "No open issues reported.", "empty"));
    }
    const runs = document.querySelector("#research-runs");
    if (runs) {
      runs.replaceChildren();
      for (const run of data.research_runs) {
        const row = element("article", undefined, "service");
        const description = element("div");
        const title = element("h3");
        const link = element("a", run.search_family.replaceAll("_", " ") + " ↗");
        link.href = "/research/" + run.id; title.append(link);
        const resultText = run.kind === "replay_study"
          ? `${Object.keys(run.summary.study?.cases ?? {}).length} comparison/stress cases`
          : run.kind === "portfolio_replay"
          ? `${run.summary.replay?.counts?.round_trips ?? 0} modeled round trips`
          : `${run.summary.screen?.complete_decisions ?? 0} complete horizon decisions`;
        description.append(title, element("p", `${resultText} · ${run.summary.data?.rounds ?? 0} audited sampling rounds`), element("small", run.id));
        row.append(description, element("span", (run.outcome ?? run.state).replaceAll("_", " ").toUpperCase(), run.outcome === "insufficient_evidence" || run.state === "technical_failure" ? "badge warning" : "badge"));
        runs.append(row);
      }
      if (!data.research_runs.length) runs.append(element("p", "No recorded research runs yet.", "empty"));
    }
    const ideas = document.querySelector("#strategy-ideas");
    const calendar = document.querySelector("#research-calendar");
    if (calendar) {
      calendar.replaceChildren();
      for (const batch of data.strategy_library.batches) {
        const validation = batch.validation_begins_at ? `validation ${batch.validation_begins_at.slice(0,10)} → ${batch.validation_end.slice(0,10)}` : "validation awaits prospective freeze";
        const shadow = batch.holdout_end ? `shadow ends ${batch.holdout_end.slice(0,10)}` : "shadow awaits completed calibration";
        calendar.append(element("p", `UTC development ${batch.starts_at.slice(0,10)} → ${batch.development_end.slice(0,10)} · ${validation} · ${shadow}. ${batch.calendar_version === "fixed_v1" ? "Historical fixed plan" : "Prospective calendar"} ${batch.id}${batch.validation_frozen_at ? " · validation frozen " + batch.validation_frozen_at : ""}`, "muted prose"));
      }
      if (!data.strategy_library.batches.length) calendar.append(element("p", "The first research registration creates its development plan.", "empty"));
    }
    if (ideas) {
      ideas.replaceChildren();
      for (const idea of data.strategy_library.ideas) {
        const row = element("article", undefined, "service");
        const description = element("div");
        description.append(element("h3", idea.title), element("p", idea.mechanism), element("small", `${idea.feature_family} · ${idea.id}`));
        row.append(description, element("span", "PERMANENT", "badge")); ideas.append(row);
      }
      if (!data.strategy_library.ideas.length) ideas.append(element("p", "No ideas registered yet.", "empty"));
    }
    const activity = document.querySelector("#recent-activity");
    if (activity) {
      activity.replaceChildren();
      for (const event of data.activity) {
        const row = element("article", undefined, "service");
        const description = element("div");
        description.append(element("h3", event.service), element("p", event.message));
        row.append(description, element("span", event.importance.toUpperCase(), "badge")); activity.append(row);
      }
    }
    showTime(data.as_of);
    connection.textContent = "CONNECTED";
    connection.className = "badge";
  } catch {
    connection.textContent = "STALE · RETRYING";
    connection.className = "badge warning";
  } finally {
    window.setTimeout(refresh, 5000);
  }
}
window.setTimeout(refresh, 5000);
