# Security

## How the bridge protects you

- **Local only.** The server binds to `127.0.0.1`. Nothing on your network can reach it directly; the HTTPS tunnel you choose is the only way in.
- **Secret URL.** The MCP endpoint is `/<secret>/mcp`, with a 32-byte random secret (`--new-secret`). Any other path returns 404. The server refuses to start with a short or placeholder secret.
- **Host and origin checks.** DNS-rebinding protection only accepts the hosts in `public_hosts` (plus localhost) and browser origins from claude.ai.
- **Folder jail.** `read_file` only opens text files inside the project's configured folder; `..`, absolute paths and other extensions are rejected.
- **No deletes.** Nothing is ever deleted. Cards are backed up before being replaced; mailbox messages are new files, never edits.
- **Minimal logs.** `data/activity.log` records which tool ran and when, never the contents.

## What you are responsible for

- Anyone with your connector URL can read every folder in your config and write cards and mailbox messages. Treat the URL like a password.
- Only list folders you are comfortable exposing to your own Claude projects. Leave out folders with credentials, `.env` files, bank statements or other people's personal data.
- Keep `config.json` out of git and out of synced folders (it is in `.gitignore`).
- If the URL leaks: generate a new secret, restart the bridge, and update the connector in claude.ai.
- When your computer is off, the connector simply doesn't answer.

## Reporting a vulnerability

Please open a GitHub security advisory ("Report a vulnerability" in the Security tab) instead of a public issue. Don't include real secrets or URLs in reports.
