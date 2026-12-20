#!/usr/bin/env bash
set -euo pipefail
# Root-only local deployment. Usage: sudo bash deploy/install.sh <public-IP>
# Requires PostgreSQL 18, checksum-verified uv/Caddy, and the managed Python runtime.
if [[ $EUID -ne 0 || $# -ne 1 ]]; then
  echo 'Usage: sudo bash deploy/install.sh <public-IP>' >&2
  exit 2
fi
# execution_dashboard_delegate_guard_begin
# A collection reinstall cannot silently retain a prior funded control delegate.
for peritus_dashboard_delegate in /etc/sudoers.d/peritus-execution-dashboard /etc/systemd/system/peritus-lab.service.d/execution.conf; do
  if [[ -e $peritus_dashboard_delegate || -L $peritus_dashboard_delegate ]]; then
    echo 'Review and remove the prepared execution-dashboard delegate before collection installation.' >&2
    exit 2
  fi
done
# execution_dashboard_delegate_guard_end
command -v uv >/dev/null
command -v caddy >/dev/null
command -v psql >/dev/null
command -v bwrap >/dev/null
# Refuse before changing source or stopping any protection service. Collection
# installation is not a funded/source-policy handover and must never strand held
# positions or uncertain signatures. Old foundation databases remain readable.
if [[ $(runuser -u postgres -- psql -X -qAt -d postgres -c "SELECT EXISTS(SELECT FROM pg_database WHERE datname='peritus')") == t ]]; then
  runuser -u postgres -- psql -X -q -v ON_ERROR_STOP=1 -d peritus <<'SQL'
DO $$ BEGIN
 IF to_regclass('public.control') IS NOT NULL THEN
   IF EXISTS(SELECT FROM public.control WHERE authorized_capital<>0 OR execution_mode NOT IN ('disabled','shadow')) THEN
     RAISE EXCEPTION 'Collection installation requires a reviewed flat disabled funded handover';
   END IF;
 END IF;
 IF to_regclass('public.execution_intent') IS NOT NULL THEN
   IF EXISTS(SELECT FROM public.execution_intent WHERE phase NOT IN ('finalized','cancelled')) THEN
     RAISE EXCEPTION 'Recover original execution intents before collection installation';
   END IF;
 END IF;
 IF to_regclass('public.execution_wallet_book') IS NOT NULL THEN
   IF EXISTS(SELECT FROM public.execution_wallet_book b JOIN public.execution_wallet_event e
     ON e.wallet=b.wallet AND e.sequence=b.sequence WHERE e.state->'pending'<>'{}'::jsonb
       OR EXISTS(SELECT FROM jsonb_each(e.state->'positions') p WHERE coalesce(p.value->>'units','0')<>'0')) THEN
     RAISE EXCEPTION 'Preserve held wallet protection and complete the original handover before installation';
   END IF;
 END IF;
END $$;
SQL
fi
for peritus_funded_unit in peritus-executor.service peritus-signer.service; do
  if systemctl cat "$peritus_funded_unit" >/dev/null 2>&1; then
    systemctl stop "$peritus_funded_unit"
    systemctl disable "$peritus_funded_unit"
  fi
done
peritus_source=$(cd "$(dirname "$0")/.." && pwd)
install -m 0644 "$peritus_source/deploy/peritus-test-lock.conf" /etc/tmpfiles.d/peritus-test-lock.conf
systemd-tmpfiles --create /etc/tmpfiles.d/peritus-test-lock.conf
for peritus_identity in peritus_lab peritus_collector peritus_proxy peritus_check peritus_research peritus_agent peritus_evaluator peritus_model; do
  if ! id "$peritus_identity" >/dev/null 2>&1; then
    useradd --system --user-group --no-create-home --home-dir "/var/lib/$peritus_identity" --shell /usr/sbin/nologin "$peritus_identity"
  fi
done
getent group peritus_data >/dev/null || groupadd --system peritus_data
getent group peritus_capture >/dev/null || groupadd --system peritus_capture
getent group peritus_job_archive >/dev/null || groupadd --system peritus_job_archive
# Remove obsolete memberships as well as installing the new grants. The model
# and research identities get no capture, scratch or published-report file access.
for peritus_identity in peritus_agent peritus_research peritus_lab peritus_model; do
  for peritus_group in peritus_capture peritus_data peritus_job_archive; do
    if [[ " $(id -nG "$peritus_identity") " == *" $peritus_group "* ]]; then
      gpasswd -d "$peritus_identity" "$peritus_group"
    fi
  done
done
# Published development evidence is separate from native capture and sealed work.
for peritus_identity in peritus_collector peritus_evaluator peritus_lab; do
  usermod -a -G peritus_data "$peritus_identity"
done
for peritus_identity in peritus_collector peritus_evaluator; do
  usermod -a -G peritus_capture "$peritus_identity"
  usermod -a -G peritus_job_archive "$peritus_identity"
done
install -d -m 0755 /opt/peritus/app /etc/peritus
install -d -m 0755 -o root -g root /var/lib/peritus
install -d -m 0755 -o root -g root /var/lib/peritus/releases
install -d -m 2750 -o peritus_collector -g peritus_capture /var/lib/peritus/raw
install -d -m 2750 -o peritus_collector -g peritus_capture /var/lib/peritus/normalized
install -d -m 2750 -o peritus_evaluator -g peritus_data /var/lib/peritus/research
install -d -m 0700 -o peritus_evaluator -g peritus_evaluator /var/lib/peritus/evaluation
install -d -m 2750 -o peritus_evaluator -g peritus_job_archive /var/lib/peritus/job-archive
install -d -m 0700 -o postgres -g postgres /var/lib/peritus/backups
install -d -m 0700 -o peritus_proxy -g peritus_proxy /var/lib/peritus-proxy
# Caddy uses the service account's native home; keep its ACME state persistent.
usermod --home /var/lib/peritus-proxy peritus_proxy
if systemctl cat peritus-lab.service >/dev/null 2>&1; then
  systemctl stop peritus-archive.timer peritus-backup.timer
  if systemctl cat peritus-monitor.timer >/dev/null 2>&1; then
    systemctl stop peritus-monitor.timer peritus-monitor.service
  fi
  if systemctl cat peritus-integrity.timer >/dev/null 2>&1; then
    systemctl stop peritus-integrity.timer peritus-integrity.service
  fi
  if systemctl cat peritus-maintenance.timer >/dev/null 2>&1; then
    systemctl stop peritus-maintenance.timer peritus-screen.timer peritus-maintenance.service
  fi
  systemctl stop peritus-archive.service peritus-backup.service peritus-check.service
  if systemctl cat peritus-screen.service >/dev/null 2>&1; then
    systemctl stop peritus-screen.service
  fi
  if systemctl cat peritus-replay.service >/dev/null 2>&1; then
    systemctl stop peritus-replay.service
  fi
  if systemctl cat peritus-study.service >/dev/null 2>&1; then
    systemctl stop peritus-study.service
  fi
  if systemctl cat peritus-stability.service >/dev/null 2>&1; then
    systemctl stop peritus-stability.service
  fi
  if systemctl cat peritus-research.timer >/dev/null 2>&1; then systemctl disable --now peritus-research.timer; fi
  if systemctl cat peritus-research-job.timer >/dev/null 2>&1; then systemctl disable --now peritus-research-job.timer; fi
  if systemctl cat peritus-research-input.timer >/dev/null 2>&1; then
    systemctl disable --now peritus-research-input.timer
    systemctl stop peritus-research-input.service
  fi
  if systemctl cat peritus-research-watch.timer >/dev/null 2>&1; then
    systemctl disable --now peritus-research-watch.timer
    systemctl stop peritus-research-watch.service
  fi
  for peritus_manual_unit in peritus-research.service peritus-research-tools.service peritus-research-job.service peritus-inference.service; do
    if systemctl cat "$peritus_manual_unit" >/dev/null 2>&1; then
      systemctl stop "$peritus_manual_unit"
    fi
  done
  mapfile -t peritus_shadow_units < <(systemctl list-units --all --plain --no-legend 'peritus-shadow@*' | awk '{print $1}')
  if [[ ${#peritus_shadow_units[@]} -gt 0 ]]; then
    # A source upgrade requires the old book to be drained/closed using its
    # original runtime before this installer is authorized. Never auto-rearm.
    systemctl stop "${peritus_shadow_units[@]}"
    for peritus_shadow_unit in "${peritus_shadow_units[@]}"; do
      if [[ $peritus_shadow_unit == *.timer ]]; then systemctl disable "$peritus_shadow_unit"; fi
    done
  fi
  # Enabled but unloaded instances must also stay off after the next boot.
  mapfile -t peritus_shadow_enabled < <(systemctl list-unit-files --no-legend --no-pager 'peritus-shadow@*.timer' | awk '$2 ~ /^enabled/ {print $1}')
  if [[ ${#peritus_shadow_enabled[@]} -gt 0 ]]; then systemctl disable --now "${peritus_shadow_enabled[@]}"; fi
  mapfile -t peritus_evaluation_units < <(systemctl list-units --all --plain --no-legend 'peritus-evaluate-*.service' | awk '{print $1}')
  if [[ ${#peritus_evaluation_units[@]} -gt 0 ]]; then
    systemctl stop "${peritus_evaluation_units[@]}"
  fi
  systemctl stop peritus-collector peritus-lab peritus-proxy
fi
find /var/lib/peritus/raw /var/lib/peritus/normalized -type d -exec chgrp peritus_capture {} +
find /var/lib/peritus/raw /var/lib/peritus/normalized -type d -exec chmod 2750 {} +
find /var/lib/peritus/raw /var/lib/peritus/normalized -type f ! -name '*.open' -exec chgrp peritus_capture {} +
find /var/lib/peritus/raw /var/lib/peritus/normalized -type f ! -name '*.open' -exec chmod 0640 {} +
# Previously published files were owned by the former coordinator identity.
# Revoke that identity's owner access, including cached compact input/scratch.
chown -R peritus_evaluator:peritus_evaluator /var/lib/peritus/research
find /var/lib/peritus/research -type d -exec chmod 0700 {} +
find /var/lib/peritus/research -type f -exec chmod 0600 {} +
chown peritus_evaluator:peritus_data /var/lib/peritus/research
chmod 2750 /var/lib/peritus/research
# Only published development/released evaluation trees receive data-group read.
# Queued jobs, requests and unfinished staging must never be widened on upgrade.
for peritus_public_tree in runs evaluations; do
  if [[ -d "/var/lib/peritus/research/$peritus_public_tree" && ! -L "/var/lib/peritus/research/$peritus_public_tree" ]]; then
    chown -R peritus_evaluator:peritus_data "/var/lib/peritus/research/$peritus_public_tree"
    find "/var/lib/peritus/research/$peritus_public_tree" -type d -exec chmod 2750 {} +
    find "/var/lib/peritus/research/$peritus_public_tree" -type f -exec chmod 0440 {} +
  fi
done
install -d -m 0700 -o peritus_evaluator -g peritus_evaluator /var/lib/peritus/research/jobs /var/lib/peritus/research/requests
rsync -a --delete --exclude=.git --exclude='.env*' --exclude=.venv --exclude=local_work --exclude=.pytest_cache --exclude=__pycache__ "$peritus_source/" /opt/peritus/app/
chown -R root:root /opt/peritus/app
UV_PYTHON_INSTALL_DIR=/opt/peritus/python uv sync --project /opt/peritus/app --locked --no-dev
# rsync preserves source modes, including private checkout directories and a
# group-writable developer umask. Installed code must be readable by its fixed
# service identities and writable only by its administrator. Secrets live in
# separate /etc/peritus files, never this copied source/dependency tree.
chmod -R a+rX,go-w /opt/peritus/app
runuser -u postgres -- psql -v ON_ERROR_STOP=1 -f /opt/peritus/app/deploy/bootstrap.sql
runuser -u postgres -- env PERITUS_DATABASE_DSN="dbname=peritus user=postgres host=/var/run/postgresql options='-c role=peritus_owner'" PERITUS_CONFIG_FILE=/opt/peritus/app/config/application.toml /opt/peritus/app/.venv/bin/peritus migrate
runuser -u postgres -- psql -v ON_ERROR_STOP=1 -d peritus -f /opt/peritus/app/deploy/permissions.sql
# Validate the actual identity/layout after the upgrade revokes obsolete grants,
# before restarting any data consumers. This does not evaluate sealed data.
runuser -u peritus_evaluator -- env PERITUS_DATABASE_DSN="dbname=peritus user=peritus_evaluator host=/var/run/postgresql" PERITUS_CONFIG_FILE=/opt/peritus/app/config/application.toml /opt/peritus/app/.venv/bin/peritus check-data-boundary
/opt/peritus/app/.venv/bin/python /opt/peritus/app/deploy/configure.py --env-file "$peritus_source/.env" --endpoint "$1"
runuser -u postgres -- psql -v ON_ERROR_STOP=1 -d peritus <<'SQL'
INSERT INTO service_status(name,state,summary) VALUES
 ('lab','running','Private dashboard deployed. Provider checks and chain verification are available.'),
 ('research','collection_only','Collection-only operation; optional baseline screens and autonomous research remain disabled. Manual research requires audited history and deliberate enablement; qualification and trading remain disabled.'),
 ('execution','disabled','Collection-only installation leaves funded executor and signer stopped; authorized capital remains zero.')
ON CONFLICT(name) DO UPDATE SET state=excluded.state,summary=excluded.summary,updated_at=now();
-- A new reviewed source must publish its own native audit projection. Retain
-- all original capture/audit rows while clearing the previous readiness view.
INSERT INTO service_status(name,state,summary,details) VALUES
 ('collection_integrity','unavailable','New deployed source awaits scheduled native integrity checks.',
  '{"development_data_ready":false,"research_enabled":false,"trading_authorized":false}')
ON CONFLICT(name) DO UPDATE SET state=excluded.state,summary=excluded.summary,
 details=excluded.details,updated_at=now();
SQL
install -m 0644 /opt/peritus/app/deploy/peritus-*.service /opt/peritus/app/deploy/peritus-*.timer /etc/systemd/system/
install -d -o ubuntu -g peritus_check -m 2750 /var/lib/peritus/cleanup
install -d -m 0755 /etc/systemd/journald.conf.d
install -m 0644 /opt/peritus/app/deploy/20-peritus-retention.conf /etc/systemd/journald.conf.d/
caddy fmt --overwrite /etc/peritus/Caddyfile
caddy validate --config /etc/peritus/Caddyfile --adapter caddyfile
systemctl daemon-reload
# Collection-only is the default handoff. Optional heavy research is never
# automatically re-enabled on upgrade, including a previously enabled screen.
systemctl disable --now peritus-screen.timer
systemctl enable peritus-lab peritus-collector peritus-proxy peritus-archive.timer peritus-backup.timer peritus-maintenance.timer peritus-monitor.timer peritus-integrity.timer
systemctl enable peritus-scratch-cleanup.timer
systemctl restart peritus-lab peritus-collector peritus-proxy
systemctl start peritus-archive.timer peritus-backup.timer peritus-maintenance.timer peritus-monitor.timer peritus-integrity.timer
systemctl start peritus-scratch-cleanup.timer
echo 'Peritus deployed. Use your configured owner login; verify HTTPS and service health.'
