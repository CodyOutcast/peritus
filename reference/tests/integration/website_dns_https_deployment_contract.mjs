import { existsSync, readFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { resolve } from "node:path";

const files = {
  contract: read("WEBSITE_API_CONTRACT.md"),
  nginx: read("config/website_dns_https/nginx.conf"),
  headers: read("config/website_dns_https/website-dns-proxy-headers.conf"),
  acmeInstall: read("scripts/install_win_acme.ps1"),
  acmeRequest: read("scripts/request_website_dns_certificate.ps1"),
  acmeDryRun: read("scripts/test_website_dns_acme_renewal.ps1"),
  dnsChallenge: read("scripts/cloudflare_website_dns_challenge.ps1"),
  firewall: read("scripts/install_website_dns_https_firewall.ps1"),
  proxyInstall: read("scripts/install_website_dns_https_proxy.ps1"),
  proxyStart: read("scripts/start_website_dns_https_proxy.mjs"),
  reload: read("scripts/reload_website_dns_https_proxy.ps1"),
  monitor: read("scripts/check_website_dns_https_status.mjs"),
  monitorInstaller: read("scripts/install_website_dns_https_monitor_task.ps1"),
  rotateLogs: read("scripts/rotate_website_dns_https_logs.mjs"),
  websiteServer: read("services/website_api/server.mjs"),
  websiteApiInstaller: read("scripts/install_website_api_task.ps1"),
  projection: read("services/website_api/runtime_projection.mjs"),
  publicationSource: read("services/website_api/publication_source.mjs"),
  projectionRefresh: read("scripts/refresh_website_public_projection.mjs"),
  projectionInstaller: read("scripts/install_website_public_projection_task.ps1")
};

const checks = {
  nginx_uses_dns_identity_on_private_listener: files.nginx.includes("listen 172.26.0.5:443 ssl;")
    && files.nginx.includes("server_name api.quesx.com;")
    && files.nginx.includes('$host != "api.quesx.com"')
    && files.nginx.includes("include mime.types;")
    && files.nginx.includes("include website-dns-proxy-headers.conf;")
    && !files.nginx.includes("include conf/")
    && !files.nginx.includes("0.0.0.0"),
  proxy_watchdog_is_hidden_and_service_owned: files.proxyStart.includes('backendIp: "172.26.0.5"')
    && files.proxyStart.includes("windowsHide: true")
    && files.proxyStart.includes("nginxMasterIsRunning")
    && files.proxyStart.includes("refusing to start a duplicate instance")
    && files.proxyInstall.includes('New-ScheduledTaskPrincipal -UserId "SYSTEM"')
    && files.proxyInstall.includes("New-ScheduledTaskSettingsSet -Hidden")
    && files.proxyInstall.includes("reload_website_dns_https_proxy.ps1")
    && files.reload.includes('New-ScheduledTaskPrincipal -UserId "SYSTEM"')
    && files.reload.includes('New-ScheduledTaskAction -Execute $NginxExecutable')
    && !files.proxyInstall.includes("& powershell.exe"),
  nginx_allows_only_frontend_cvm: files.nginx.includes("allow 172.26.0.16;\n        deny all;")
    && !files.nginx.includes("allow 172.26.0.5;"),
  nginx_uses_public_acme_pem_files: files.nginx.includes("api.quesx.com-chain.pem")
    && files.nginx.includes("api.quesx.com-key.pem")
    && !files.nginx.toLowerCase().includes("root-ca"),
  nginx_exposes_only_website_contract: files.nginx.includes("location ^~ /api/website/v1/")
    && files.nginx.includes("location = /api/website/v1 {\n            return 404;")
    && files.nginx.includes("location ^~ /api/website/v2/")
    && files.nginx.includes("location = /api/website/v2 {\n            return 404;")
    && files.nginx.includes("proxy_pass http://127.0.0.1:18889;")
    && files.nginx.includes("location / {")
    && files.nginx.includes("return 404;")
    && !/\/api\/(?:status|control|agent|backtests|logs|db|resources)/.test(files.nginx),
  nginx_logs_are_sanitized_and_bounded: files.nginx.includes('"$request_method $uri $server_protocol"')
    && !files.nginx.toLowerCase().includes("authorization")
    && !files.nginx.includes("$request_uri")
    && files.headers.includes('proxy_set_header Authorization "";')
    && files.rotateLogs.includes("maximumBytes: 20_971_520")
    && files.rotateLogs.includes("retainedArchives: 14"),
  dns01_automation_is_exact_and_secret_file_based: files.dnsChallenge.includes('"_acme-challenge.api.quesx.com"')
    && files.dnsChallenge.includes("cloudflare-api-token.txt")
    && files.dnsChallenge.includes("cloudflare-zone-id.txt")
    && files.dnsChallenge.includes('ValidateSet("create", "delete")')
    && !files.acmeRequest.includes("--cloudflareapitoken"),
  acme_client_is_pinned_and_renewal_is_automated: files.acmeInstall.includes("2.2.9.1701")
    && files.acmeInstall.includes("f4dc3b144841ffdba391ce168c273d7a686d45a359075e30ee4bf4ee186857d6")
    && files.acmeRequest.includes('"--validationmode", "dns-01"')
    && files.acmeRequest.includes('"--store", "pemfiles"')
    && files.acmeRequest.includes('"--installation", "script"')
    && files.reload.includes('conf\\nginx.conf')
    && files.reload.includes('-s reload')
    && files.reload.includes('"listen 172.26.0.5:443 ssl;"')
    && files.reload.includes('"location ^~ /api/website/v1/"')
    && files.reload.includes('"location ^~ /api/website/v2/"')
    && files.reload.includes('reason = "proxy_not_installed_yet"')
    && files.acmeDryRun.includes("https://acme-staging-v02.api.letsencrypt.org/")
    && !files.acmeDryRun.includes("--test"),
  firewall_is_private_and_never_opens_port_80: files.firewall.includes('-RemoteAddress "$FrontendIp/32"')
    && files.firewall.includes('-LocalAddress $BackendIp')
    && files.firewall.includes('-LocalPort $Port')
    && !files.firewall.includes("0.0.0.0/0")
    && !files.firewall.includes("LocalPort 80")
    && !files.firewall.includes('-RemoteAddress "$BackendIp/32"')
    && files.firewall.includes('"firewall-metadata.json"'),
  transport_monitor_checks_dns_tls_renewal_and_projection: files.monitor.includes("public_dns_exact")
    && files.monitor.includes("tls_hostname_trusted")
    && files.monitor.includes("renewal_task_healthy")
    && files.monitor.includes("acme_staging_dry_run_passed")
    && files.monitor.includes("active_projection_id")
    && files.monitor.includes("projection_refresh_ok")
    && files.monitor.includes("projection_refresh_fresh")
    && files.monitor.includes("projection_refresh_published")
    && files.monitor.includes("runtime_public_projection_task_not_configured_to_publish")
    && files.monitorInstaller.includes("check_website_dns_https_status.mjs")
    && files.monitorInstaller.includes("--append-log --quiet")
    && files.monitor.includes("bounded(resolver.resolve4")
    && files.monitor.includes("FirewallPolicy\\\\FirewallRules")
    && !files.monitor.includes("netsh.exe")
    && files.monitor.includes("C:\\\\Windows\\\\System32\\\\Tasks")
    && !files.monitor.includes('schtasks.exe')
    && files.monitor.includes("const projectionRefreshCadenceHours = 12;")
    && files.monitor.includes("projection_refresh_cadence_hours: projectionRefreshCadenceHours")
    && files.monitorInstaller.includes("New-ScheduledTaskSettingsSet -Hidden"),
  runtime_projection_is_approved_sanitized_and_last_known_good: files.projection.includes("buildRuntimePublication")
    && files.projection.includes("automaticSourceMissingFields")
    && files.projection.includes("correlationProjection")
    && !files.projection.includes("rule_summary:")
    && !files.projection.includes("logic_summary:")
    && !files.projection.includes("human_notes:")
    && files.publicationSource.includes("STRATEGY_SOURCE_QUERY")
    && files.publicationSource.includes("ensureWebsitePublicIdentities")
    && files.publicationSource.includes("buildAutomaticPublicationEvidence")
    && files.publicationSource.includes("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    && !files.publicationSource.includes("performance-gallery")
    && !files.projectionRefresh.includes("automatic-runtime-projection")
    && files.projectionRefresh.includes("--approved-by is required with --activate")
    && files.projectionRefresh.includes("--allow-contract-upgrade")
    && files.projectionRefresh.includes("contract_upgrade_pending")
    && files.projectionRefresh.includes("last_known_good_preserved")
    && files.projectionInstaller.includes("WindowsIdentity]::GetCurrent().Name")
    && files.projectionInstaller.includes("-LogonType Interactive")
    && files.projectionInstaller.includes("New-ScheduledTaskSettingsSet")
    && files.projectionInstaller.includes("-Hidden")
    && files.projectionInstaller.includes("[int]$RefreshHours = 12")
    && files.projectionInstaller.includes('[string]$PublisherIdentity = "tiro-website-scheduled-publisher"')
    && files.projectionInstaller.includes("$RefreshHours -lt 12")
    && files.projectionInstaller.includes('--activate --approved-by `"$PublisherIdentity`" --quiet')
    && files.projectionInstaller.includes("-At (Get-Date).AddHours($RefreshHours)")
    && files.projectionInstaller.includes("RepetitionInterval (New-TimeSpan -Hours $RefreshHours)")
    && !files.projectionInstaller.includes("RefreshMinutes")
    && !files.projectionInstaller.includes("New-ScheduledTaskTrigger -AtStartup")
    && !files.projectionInstaller.includes("New-ScheduledTaskTrigger -AtLogOn"),
  public_contract_uses_automatic_projection_without_strategy_summaries: files.contract.includes("### 3.2 Automatic public projection and optional overrides")
    && files.contract.includes("There is no strategy-summary field in the public API.")
    && files.contract.includes("destination: PublicDestination | null;")
    && files.contract.includes("Strategy codes and slugs remain stable across canonical-name and name-override"),
  public_contract_publishes_monthly_sharpe_ratio: files.contract.includes('Contract version: `2.0`')
    && files.contract.includes('formula: "mean_monthly_excess_return_div_sample_stddev_x_sqrt_12";')
    && files.contract.includes('`strategies_evaluated` is the sole owner-approved exact private-cohort')
    && files.projection.includes("buildSharpeRatioDistribution(strategies)")
    && !files.publicationSource.includes("AS robust_factor")
    && files.publicationSource.includes('precision: "exact"'),
  metamind_public_identity_defaults_are_consistent: files.contract.includes("# MetaMind website API contract")
    && files.contract.includes("https://metamind.metasignalspro.com/problems/invalid-filter")
    && files.contract.includes("methodology_public_monthly_snapshot_v4")
    && files.websiteServer.includes('const publicWebsiteOrigin = "https://metamind.metasignalspro.com"')
    && files.websiteServer.includes("s-maxage=43200")
    && files.websiteApiInstaller.includes("https://metamind.metasignalspro.com,https://metasignalspro.com")
    && files.websiteApiInstaller.includes("metamind.metasignalspro.com,darwinex.com")
    && files.projection.includes('evidence.source.provider = "metasignals_pro"')
    && files.publicationSource.includes('label: "MetaMind historical evaluation"'),
  public_contract_matches_operator_edge_factor_flow: files.contract.includes("### 6.12 EdgeFactor")
    && files.contract.includes("value = PF(3m) / PF(12m)")
    && files.contract.includes("edge_factor: PublicEdgeFactor;")
    && files.publicationSource.includes("buildAutomaticEdgeFactor(row)")
    && !files.projection.includes("scheduleEdgeFactorBackfills"),
  website_authentication_is_disabled_without_exposing_management: !files.websiteServer.includes("resolveWebsiteTokens")
    && !files.websiteServer.includes("WWW-Authenticate")
    && files.nginx.includes("location ^~ /api/website/v1/")
    && files.nginx.includes("location = /api/website/v1 {\n            return 404;")
    && files.nginx.includes("location ^~ /api/website/v2/")
    && files.nginx.includes("location = /api/website/v2 {\n            return 404;")
};

const runtime = runtimeChecks();
const failures = Object.entries({ ...checks, ...runtime.required }).filter(([, ok]) => !ok).map(([name]) => name);
if (failures.length) {
  console.error(JSON.stringify({ ok: false, failures, checks, runtime }, null, 2));
  process.exit(1);
}
console.log(JSON.stringify({ ok: true, checks, runtime }, null, 2));

function runtimeChecks() {
  const wacs = "C:\\ProgramData\\Tiro\\win-acme\\wacs.exe";
  const nginx = "C:\\ProgramData\\Tiro\\nginx\\nginx.exe";
  const wacsVersion = existsSync(wacs) ? spawnSync(wacs, ["--version"], { encoding: "utf8", timeout: 30000 }) : null;
  const nginxVersion = existsSync(nginx) ? spawnSync(nginx, ["-v"], { encoding: "utf8" }) : null;
  const oldSourceFiles = [
    "scripts/initialize_website_tls.ps1",
    "scripts/install_website_tls_certificate.ps1",
    "scripts/install_website_https_proxy.ps1",
    "scripts/check_website_https_status.ps1",
    "scripts/rotate_website_api_token.ps1",
    "tests/integration/website_https_deployment_contract.mjs",
    "BACKEND_PRIVATE_HTTPS_RUNBOOK.md",
    "BACKEND_PRIVATE_HTTPS_STATUS.md"
  ];
  const dns = spawnSync("powershell.exe", ["-NoProfile", "-Command", "@(Resolve-DnsName api.quesx.com -Type A -Server 1.1.1.1 -DnsOnly -ErrorAction SilentlyContinue | ? Type -eq A | % IPAddress) -join ','"], { encoding: "utf8", timeout: 30000 });
  return {
    required: {
      win_acme_installed_at_pinned_version: wacsVersion?.status === 0 && `${wacsVersion.stdout}${wacsVersion.stderr}`.includes("2.2.9.1701"),
      official_nginx_runtime_preserved: nginxVersion?.status === 0 && `${nginxVersion.stdout}${nginxVersion.stderr}`.includes("nginx/1.31.2"),
      private_ca_runtime_removed: !existsSync("C:\\ProgramData\\Tiro\\website-tls"),
      obsolete_private_https_source_removed: oldSourceFiles.every((path) => !existsSync(resolve(path))),
      website_token_runtime_removed: !existsSync(resolve("local_work/control/website_api_token.txt"))
        && !existsSync(resolve("local_work/control/website_api_token.previous.txt"))
        && !existsSync(resolve("local_work/control/website_api_security_metadata.json"))
    },
    external: {
      public_dns_a_records: dns.status === 0 ? dns.stdout.trim().split(",").filter(Boolean) : [],
      expected_public_dns_ready: dns.status === 0 && dns.stdout.trim() === "43.173.72.35",
      public_certificate_present: existsSync("C:\\ProgramData\\Tiro\\website-dns-https\\certificates\\api.quesx.com-chain.pem")
    }
  };
}

function read(path) { return readFileSync(resolve(path), "utf8"); }
