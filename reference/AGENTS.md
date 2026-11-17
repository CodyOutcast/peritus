# Repository instructions

These instructions apply to all Codex work in this repository.

## Strategy author names

- `(Vincent)` is a literal internal author marker, not a variant label or a uniqueness token. Preserve it in internal strategy names and operator dashboard titles, including when it originally follows the asset/timeframe.
- Never remove, hash, or truncate `(Vincent)`. Duplicate-name hashes may be appended separately while preserving the readable author marker.
- Recover missing attribution only from original recorded names; do not assign Vincent attribution to other strategies. Public website identities retain their separate opaque naming contract.

## Frontend server access

- Obtain explicit user permission for frontend server access for the current task before connecting to it. A backend change, audit request, dashboard alignment request, or general instruction to finish implementation does not by itself grant that permission.
- This includes read-only inspections, directory listings, file downloads, remote tests, logs, edits, uploads, service restarts, and deployments through SSH, SFTP, HTTP, or any other access method.
- The frontend server currently includes `43.160.195.3` and `/home/ubuntu/Tiro_dashboard`. The rule also applies if its address or location changes.
- Do not retrieve or use stored frontend server credentials until access is explicitly authorized.
- Previous frontend access does not grant permission for a new task. When access is needed, explain the intended actions and ask for permission in chat. Continue independent local work while awaiting the reply.
- Local backend code and local frontend alignment documentation can be inspected or changed within the user's authorized task without accessing the frontend server.

## Audits and temporary files

- When the user asks for an audit, review, investigation, or status check in chat, report the findings in chat by default.
- Do not automatically create temporary or persistent audit reports, diagnostic dumps, exported logs, or other files solely to record the findings. Create such a file only when the user explicitly requests it.
- Prefer inspecting existing logs and records and processing diagnostic results in memory.
- Necessary test fixtures or transient build files are allowed when required for verification. Keep them scoped to the task and remove them when finished. Do not leave audit staging files or directories behind.
- Preserve normal application records, research evidence, and required operational artifacts; these are not disposable audit files.
