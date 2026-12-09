# How to set up Claude Project Bridge

This takes about 20 minutes, from nothing to your projects talking to each other.

## 1. What you need

- A computer that stays on while you use Claude (Windows, macOS or Linux).
- Python 3.10 or newer. Check with `python --version`.
- A claude.ai plan that supports custom connectors.
- A free [Tailscale](https://tailscale.com) account. You can use another HTTPS tunnel instead; see step 6.

## 2. Install

```bash
git clone https://github.com/Arel32/claude-project-bridge.git
cd claude-project-bridge
pip install -r requirements.txt
cp config.example.json config.json        # Windows: copy config.example.json config.json
```

## 3. Create your secret

```bash
python project_bridge.py --new-secret
```

Copy the output into `config.json` as the value of `"secret"`. This secret becomes part of the connector URL, and anyone with the URL can use the bridge. Don't share it, don't commit it, and don't put it in a synced folder.

## 4. Describe your projects

Each entry in `"projects"` is one project your Claude projects can consult:

| Field | Meaning |
|---|---|
| `name` | The name Claude will use. Names are matched loosely, so `"pricing"` finds `"Pricing 2026"` |
| `folder` | The project's folder. Its text files can be searched and read |
| `card` | The card file inside the folder. Default: `_card.md` |
| `card_editable` | `false` makes the card read-only, for example a vault index |
| `depth` | How many subfolder levels get searched. Default: 3 |
| `extra_folders` | More folders to search but not list, for example a backup of the project's memory |
| `claude_code_folder` | The working folder of a Claude Code project. Its `CLAUDE.md`, memory and latest chats get searched |

Other settings:

- `"projects_roots"`: folders where **every subfolder is a project**, named after the subfolder, so a new project shows up without touching the config. Example: `"projects_roots": [{"folder": "~/Synced", "card": "_card.md"}]`. Subfolders starting with `_` or `.` are skipped (handy for the mailbox). And if a project that doesn't exist yet updates its card or asks something, its folder is created in the first of these folders and it joins the list.
- `"discover_claude_code": true` adds every Claude Code project on this computer automatically, named after its working folder.
- `"mailbox"` is the folder where questions and answers are kept. If you put it inside Google Drive or Dropbox, your projects can also reach it through those connectors.
- `"mailbox_hint"` is an optional note added to each message's reply instructions, for example `"Drive: My PC/Shared/mailbox"`.
- `"server_name"` is the name that shows up in claude.ai.
- `"utc_offset_hours"` is your time zone (for example `-5` for New York or `1` for Berlin), used for message dates and thread ids.

**Cards are where the autonomy comes from.** A card is a short markdown page per project: what it is, its current status, its decisions and key numbers, and where each thing lives. Start with a few lines. Projects will keep their own cards up to date with `update_card` once they're told to (see step 8).

## 5. Run it

```bash
python project_bridge.py
```

You should see `Uvicorn running on http://127.0.0.1:8790`. Leave that window open for now (step 9 makes it start on its own). Opening the address in a browser doesn't tell you much, because the page just keeps loading while it waits for messages. The real test is step 7.

## 6. Publish it over HTTPS

claude.ai needs a public HTTPS address. With Tailscale:

1. Install Tailscale and sign in.
2. Run `tailscale funnel --bg 8790`. The first time, it gives you a link to enable Funnel for your tailnet. Open it, approve, and run the command again.
3. Your address is `https://<computer-name>.<tailnet>.ts.net`. Put that host name in `"public_hosts"` in `config.json` and restart the bridge.

`--bg` keeps the funnel on across reboots. To turn it off, run `tailscale funnel --https=443 off`.

If you use another tunnel (Cloudflare Tunnel, ngrok), point it at `http://127.0.0.1:8790` and add its host name to `"public_hosts"`.

## 7. Add it to claude.ai

1. Open **Settings → Connectors → Add custom connector**.
2. Name: whatever you like, for example *My Projects*.
3. URL: `https://<your-public-host>/<your-secret>/mcp`
4. Authentication: none. The secret in the URL already does that job.
5. In any chat, open the tools menu and make sure the connector is on.

Try it in a project: *"List my projects with the My Projects connector."*

## 8. Make it automatic

**Recommended: install the skill.** Zip the `skill/project-bridge` folder and upload it in claude.ai under **Settings → Capabilities → Skills**. It teaches every project the order to follow, gives all cards the same shape, and covers what to do when your computer is off.

If you'd rather not use a skill, add this to your **personal preferences** in claude.ai (in Settings) so you don't have to name the connector every time:

> When I say another project has some information, or a fact lives in another project, use the "My Projects" connector to get it yourself without asking me: read_card first, then search_project, and if it isn't there, ask (it stays in the mailbox). At the start of a conversation, call inbox with this project's name and answer what is waiting. When you save something important or finish a task, refresh this project's card with update_card.

### Automatic answers (optional)

A claude.ai project only works while one of its chats is open, so without this a question waits in the mailbox until you open the project it was sent to.

If [Claude Code](https://docs.claude.com/en/docs/claude-code/overview) is installed and logged in on the same computer, add this to `config.json` and restart the server:

```json
"auto_answer": { "enabled": true, "model": "sonnet" }
```

It only fires when a project asks a question or a follow-up: nothing runs in the background. About 10 seconds later, the server runs Claude Code as the receiving project, and only that one: the bridge refuses it any read of another project, the project list and every writing tool. It can read that project's card, search it and open its files: no shell, no file editing, no web. If it finds the answer, it writes it in the thread, marked as automatic. If not, it leaves a note and the question stays open for when you open the project; `pending` lists all of them.

Each answer is one short Claude Code run and counts against your plan like any other request. `data/activity.log` records the turns and tokens of every run. Other options: `delay_seconds` (wait before answering, default 10), `timeout_seconds` (300), `max_parallel` (how many at once, 2), `max_per_thread` (attempts per thread, 3), `label` (the line added to automatic answers) and `command` (the path to Claude Code if it isn't on your PATH).

## 9. Start it with your computer

- **Windows:** `powershell -ExecutionPolicy Bypass -File scripts\install-windows-task.ps1` creates a task that starts the bridge with no window when you sign in, and restarts it if it stops.
- **Linux:** use `scripts/project-bridge.service` (instructions inside the file).
- **macOS:** a LaunchAgent that runs `python3 /path/to/project_bridge.py` with `KeepAlive` set to `true`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| claude.ai says it can't connect | Is the bridge running? Is the tunnel on? Is the host name in `public_hosts`? |
| 404 | The secret in the URL doesn't match the one in `config.json` |
| 421 or "Invalid Host header" | Add the public host name to `public_hosts` and restart |
| A search finds nothing | Use more specific words. It's keyword search, and it handles English and Spanish stems |
| Nothing is logged with `pythonw` | Look in `data/server.log` |

Every tool call is logged in `data/activity.log`, with the time and tool but no contents. Card backups go to `data/card-history/`.
