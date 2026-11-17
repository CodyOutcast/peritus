import { createHash } from "node:crypto";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import pg from "pg";

const workspaceRoot = resolve(process.cwd());
loadDotEnv(resolve(process.env.TIRO_DOTENV_PATH || join(workspaceRoot, ".env")));

const migrationDirs = [
  ["migration", join(workspaceRoot, "db", "migrations")],
  ["seed", join(workspaceRoot, "db", "seeds")]
];
let lastClientConfig = null;

function loadDotEnv(path) {
  if (!existsSync(path)) return;

  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;

    const match = trimmed.match(/^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$/);
    if (!match || process.env[match[1]] !== undefined) continue;

    process.env[match[1]] = normalizeDotEnvValue(match[2]);
  }
}

function normalizeDotEnvValue(rawValue) {
  let value = rawValue.trim();
  const quote = value[0];
  if ((quote === "\"" || quote === "'") && value.endsWith(quote)) {
    value = value.slice(1, -1);
  }
  if (quote === "\"") {
    value = value.replace(/\\n/g, "\n").replace(/\\r/g, "\r").replace(/\\"/g, "\"");
  }
  return value;
}

function sha256Text(value) {
  return createHash("sha256").update(value).digest("hex");
}

function collectSqlFiles() {
  return migrationDirs.flatMap(([kind, dir]) => {
    if (!existsSync(dir)) return [];
    return readdirSync(dir)
      .filter((file) => file.endsWith(".sql"))
      .sort()
      .map((file) => ({
        kind,
        name: `${kind}s/${file}`,
        path: join(dir, file)
      }));
  });
}

function sslConfig() {
  const dsn = process.env.POSTGRES_DSN || "";
  if (/sslmode=(require|verify-ca|verify-full)/i.test(dsn) || /ssl=true/i.test(dsn)) {
    return { rejectUnauthorized: false };
  }
  return undefined;
}

function postgresClientConfig() {
  const dsn = process.env.POSTGRES_DSN || "";
  const normalized = normalizePostgresDsn(dsn);
  if (typeof normalized === "string") {
    return {
      connectionString: normalized,
      ssl: sslConfig(),
      connectionTimeoutMillis: 10000
    };
  }

  return {
    ...normalized,
    ssl: normalized.ssl || sslConfig(),
    connectionTimeoutMillis: 10000
  };
}

function normalizePostgresDsn(dsn) {
  const trimmed = dsn.trim();
  if (/^postgres(?:ql)?:\/\//i.test(trimmed)) {
    return trimmed;
  }

  const keyValueBody = trimmed
    .replace(/^pgsql:\/\//i, "")
    .replace(/^pgsql:/i, "")
    .replace(/^postgres(?:ql)?:/i, "");

  if (!/(^|;)host\s*=/.test(keyValueBody)) {
    return trimmed;
  }

  const values = Object.fromEntries(
    keyValueBody
      .split(";")
      .map((part) => part.trim())
      .filter(Boolean)
      .map((part) => {
        const index = part.indexOf("=");
        if (index < 0) return null;
        return [part.slice(0, index).trim().toLowerCase(), part.slice(index + 1).trim()];
      })
      .filter(Boolean)
  );

  return {
    host: values.host,
    port: values.port ? Number(values.port) : undefined,
    database: values.dbname || values.database,
    user: values.user || values.username,
    password: values.password,
    ssl: /^(require|verify-ca|verify-full|true)$/i.test(values.sslmode || values.ssl || "")
      ? { rejectUnauthorized: false }
      : undefined
  };
}

function redactClientConfig(config) {
  if (config.connectionString) {
    return {
      connectionString: config.connectionString.replace(/:\/\/([^:/?#]+):([^@/?#]*)@/, "://$1:***@"),
      ssl: Boolean(config.ssl)
    };
  }

  return {
    host: config.host,
    port: config.port,
    database: config.database,
    user_present: Boolean(config.user),
    password_present: Boolean(config.password),
    ssl: Boolean(config.ssl)
  };
}

async function ensureMigrationTable(client) {
  await client.query(`
    CREATE TABLE IF NOT EXISTS tiro_schema_migration (
      filename TEXT PRIMARY KEY,
      kind TEXT NOT NULL,
      sha256 TEXT NOT NULL,
      applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
  `);
}

async function applySqlFile(client, file) {
  const sql = readFileSync(file.path, "utf8");
  const hash = sha256Text(sql);
  const existing = await client.query("SELECT sha256 FROM tiro_schema_migration WHERE filename = $1", [file.name]);

  if (existing.rows[0]?.sha256 === hash) {
    return { file: file.name, status: "skipped", sha256: hash };
  }

  await client.query("BEGIN");
  try {
    await client.query(sql);
    await client.query(
      `
        INSERT INTO tiro_schema_migration (filename, kind, sha256, applied_at)
        VALUES ($1, $2, $3, now())
        ON CONFLICT (filename)
        DO UPDATE SET kind = EXCLUDED.kind, sha256 = EXCLUDED.sha256, applied_at = now()
      `,
      [file.name, file.kind, hash]
    );
    await client.query("COMMIT");
    return { file: file.name, status: existing.rowCount ? "updated" : "applied", sha256: hash };
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  }
}

async function smokeWrite(client) {
  const eventId = `SMOKE-${Date.now()}`;
  await client.query("BEGIN");
  try {
    await client.query(
      `
        INSERT INTO workflow_event (event_id, state, status, payload_json)
        VALUES ($1, 'system.db_smoke', 'completed', '{"rollback": true}'::jsonb)
      `,
      [eventId]
    );
    const result = await client.query("SELECT event_id FROM workflow_event WHERE event_id = $1", [eventId]);
    await client.query("ROLLBACK");
    return result.rows[0]?.event_id === eventId;
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  }
}

async function main() {
  if (!process.env.POSTGRES_DSN) {
    throw new Error("POSTGRES_DSN is not configured.");
  }

  const clientConfig = postgresClientConfig();
  lastClientConfig = clientConfig;
  const client = new pg.Client(clientConfig);
  const files = collectSqlFiles();
  const results = [];

  await client.connect();
  try {
    await ensureMigrationTable(client);
    for (const file of files) {
      results.push(await applySqlFile(client, file));
    }
    const smokeWriteOk = await smokeWrite(client);

    console.log(
      JSON.stringify(
        {
          ok: true,
          applied: results.filter((result) => result.status === "applied").length,
          updated: results.filter((result) => result.status === "updated").length,
          skipped: results.filter((result) => result.status === "skipped").length,
          files: results.map(({ file, status, sha256 }) => ({
            file,
            status,
            sha256
          })),
          connection: redactClientConfig(clientConfig),
          smoke_write_ok: smokeWriteOk
        },
        null,
        2
      )
    );
  } finally {
    await client.end();
  }
}

function serializeError(error) {
  if (!(error instanceof Error)) {
    return { message: String(error) };
  }
  const nestedErrors = Array.isArray(error.errors)
    ? error.errors.map((nestedError) => serializeError(nestedError))
    : undefined;
  return {
    name: error.name,
    message: error.message,
    code: error.code,
    errno: error.errno,
    syscall: error.syscall,
    address: error.address,
    port: error.port,
    errors: nestedErrors,
    stack: error.stack
  };
}

main().catch((error) => {
  console.error(
    JSON.stringify(
      {
        ok: false,
        connection: lastClientConfig ? redactClientConfig(lastClientConfig) : null,
        error: serializeError(error)
      },
      null,
      2
    )
  );
  process.exitCode = 1;
});
