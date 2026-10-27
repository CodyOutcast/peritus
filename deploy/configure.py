"""Root-only local provisioning. Never prints credentials or changes bootstrap .env."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import pwd
import secrets

from dotenv import dotenv_values
from peritus.web.auth import PASSWORDS
from peritus.settings import write_environment as write_env, normalize_values


def research_environments(common,values):
    base={key:common[key] for key in ('PERITUS_CONFIG_FILE','PERITUS_DATA_DIR')}
    return {
        'research.env':dict(base,PERITUS_DATABASE_DSN='dbname=peritus host=/var/run/postgresql user=peritus_agent'),
        'model.env':dict(base,PERITUS_DATABASE_DSN='dbname=peritus host=/var/run/postgresql user=peritus_model',
            DEEPINFRA_API_KEY=values.get('DEEPINFRA_API_KEY') or '',DEEPSEEK_API_KEY=values.get('DEEPSEEK_API_KEY') or '',
            UNIFUNCS_API_KEY=values.get('UNIFUNCS_API_KEY') or ''),
        'evaluate.env':dict(base,PERITUS_DATABASE_DSN='dbname=peritus host=/var/run/postgresql user=peritus_evaluator'),
        'integrity.env':dict(base,PERITUS_DATABASE_DSN='dbname=peritus host=/var/run/postgresql user=peritus_evaluator'),
        'finalist.env':dict(base,PERITUS_DATABASE_DSN='dbname=peritus host=/var/run/postgresql user=peritus_evaluator')}


def monitor_environment(common,values):
    return {**{key:common[key] for key in ('PERITUS_CONFIG_FILE','PERITUS_DATA_DIR')},
        'PERITUS_DATABASE_DSN':'dbname=peritus host=/var/run/postgresql user=peritus_check',
        **{key:values.get(key) or '' for key in ('PERITUS_ALERT_WEBHOOK_URL','PERITUS_HEARTBEAT_URL')}}


def shadow_environment(common,values):
    return {**{key:common[key] for key in ('PERITUS_CONFIG_FILE','PERITUS_DATA_DIR')},
        'PERITUS_DATABASE_DSN':'dbname=peritus host=/var/run/postgresql user=peritus_evaluator',
        **{key:values.get(key) or '' for key in ('JUPITER_API_KEY','HELIUS_API_KEY','PERITUS_TRADING_WALLET_ADDRESS')}}


def executor_environment(common,values):
    # Prepared only. The collection configurator never writes a funded env file.
    return {**{key:common[key] for key in ('PERITUS_CONFIG_FILE','PERITUS_DATA_DIR')},
        'PERITUS_DATABASE_DSN':'dbname=peritus host=/var/run/postgresql user=peritus_executor',
        **{key:values.get(key) or '' for key in ('JUPITER_API_KEY','HELIUS_API_KEY','PERITUS_TRADING_WALLET_ADDRESS')}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--endpoint", required=True, help="Public IPv4 address")
    parser.add_argument("--apply-dashboard", action="store_true", help="Apply explicit bootstrap login changes")
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise PermissionError("Root is required")
    address = str(ipaddress.IPv4Address(args.endpoint))
    values = normalize_values(dict(dotenv_values(args.env_file, interpolate=False)))
    root = Path("/etc/peritus")
    root.mkdir(mode=0o755, exist_ok=True)
    lab_file = root / "lab.env"
    previous = dict(dotenv_values(lab_file, interpolate=False)) if lab_file.exists() else {}
    common = {"PERITUS_CONFIG_FILE": "/opt/peritus/app/config/application.toml",
              "PERITUS_DATA_DIR": "/var/lib/peritus"}
    lab = dict(common, PERITUS_DATABASE_DSN="dbname=peritus host=/var/run/postgresql user=peritus_lab",
               PERITUS_EXECUTION_DASHBOARD_ENABLED="false",
               PERITUS_DASHBOARD_HOSTNAME=address,
               PERITUS_DASHBOARD_USERNAME=previous.get("PERITUS_DASHBOARD_USERNAME") or values.get("PERITUS_DASHBOARD_USERNAME") or "owner",
               PERITUS_DASHBOARD_SESSION_SECRET=previous.get("PERITUS_DASHBOARD_SESSION_SECRET") or values.get("PERITUS_DASHBOARD_SESSION_SECRET") or secrets.token_urlsafe(48))
    supplied_hash = previous.get("PERITUS_DASHBOARD_PASSWORD_HASH") or values.get("PERITUS_DASHBOARD_PASSWORD_HASH")
    if args.apply_dashboard:
        lab["PERITUS_DASHBOARD_USERNAME"] = values.get("PERITUS_DASHBOARD_USERNAME") or lab["PERITUS_DASHBOARD_USERNAME"]
        supplied_hash = values.get("PERITUS_DASHBOARD_PASSWORD_HASH") or supplied_hash
    if not supplied_hash:
        password = secrets.token_urlsafe(24)
        supplied_hash = PASSWORDS.hash(password)
        home = Path("/home/ubuntu/.config/peritus")
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        user = pwd.getpwnam("ubuntu")
        os.chown(home, user.pw_uid, user.pw_gid)
        login = home / "initial-login.txt"
        descriptor = os.open(login, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as out:
            out.write(f"Endpoint: https://{address}\nUsername: {lab['PERITUS_DASHBOARD_USERNAME']}\nPassword: {password}\n")
        os.chown(login, user.pw_uid, user.pw_gid)
    lab["PERITUS_DASHBOARD_PASSWORD_HASH"] = supplied_hash
    write_env(lab_file, lab)
    if args.apply_dashboard and values.get("PERITUS_DASHBOARD_PASSWORD_HASH"):
        Path("/home/ubuntu/.config/peritus/initial-login.txt").unlink(missing_ok=True)
    # The graph identity has no provider keys/private SQL. Only the narrowly
    # scoped inference broker loads model keys; jobs/evaluator remain key-free.
    for name,environment in research_environments(common,values).items():write_env(root/name,environment)
    write_env(root/'monitor.env',monitor_environment(common,values))
    write_env(root/'shadow.env',shadow_environment(common,values))
    cos_names = ("TencentCloud_COS_endpoint", "COS_BUCKET", "COS_REGION", "COS_SECRET_ID", "COS_SECRET_KEY", "COS_SECURITY_TOKEN")
    cloud = {key: values.get(key) or "" for key in cos_names}
    collector = dict(common, **cloud, PERITUS_DATABASE_DSN="dbname=peritus host=/var/run/postgresql user=peritus_collector",
                     HELIUS_API_KEY=values.get("HELIUS_API_KEY") or "",
                     JUPITER_API_KEY=values.get("JUPITER_API_KEY") or "")
    write_env(root / "collector.env", collector)
    write_env(root / "backup.env", dict(common, **cloud,
              PERITUS_DATABASE_DSN="dbname=peritus host=/var/run/postgresql user=postgres"))
    checks = dict(common, **cloud, PERITUS_DATABASE_DSN="dbname=peritus host=/var/run/postgresql user=peritus_check")
    for key in ("HELIUS_API_KEY","DEEPINFRA_API_KEY","DEEPSEEK_API_KEY","JUPITER_API_KEY","PERITUS_TRADING_WALLET_ADDRESS"):
        checks[key] = values.get(key) or ""
    write_env(root / "checks.env", checks)
    ready = root / "cos-ready"
    ready.unlink(missing_ok=True)
    if all(cloud.get(key) for key in ("COS_BUCKET", "COS_REGION", "COS_SECRET_ID", "COS_SECRET_KEY")):
        from peritus.operations.cos import roundtrip
        from peritus.settings import load_settings
        try:
            roundtrip(load_settings(args.env_file))
            ready.touch(mode=0o600)
            print("COS encrypted round-trip verified; archival timer enabled.")
        except Exception as exc:
            print(f"COS verification failed ({type(exc).__name__}); archival remains disabled.")
    # Explicit ACME issuer is required for a public IP; do not use local/self-signed TLS.
    caddy = f"""{{
    admin off
    default_sni {address}
}}
https://{address} {{
    tls {{
        issuer acme {{
            dir https://acme-v02.api.letsencrypt.org/directory
            profile shortlived
        }}
    }}
    reverse_proxy 127.0.0.1:8000
}}
"""
    (root / "Caddyfile").write_text(caddy)
    os.chmod(root / "Caddyfile", 0o644)
    print("Service-scoped credentials configured. Bootstrap .env preserved. Existing owner login retained unless explicitly applied.")


if __name__ == "__main__":
    main()
