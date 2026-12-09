# Changelog

## 1.3.1 (2026-12-09)

- A subfolder of a projects root that a configured project already uses as an extra folder is no longer listed as a project of its own

## 1.3.0 (2026-12-09)

- New: `projects_roots`. Every subfolder of these folders is a project, so new projects show up without editing the config. A project that doesn't exist yet gets its folder when it first updates its card or asks something
- Automatic answers can only read the project they answer for: each run gets a one-time token, and the bridge refuses it other projects, the project list and every writing tool

## 1.2.0 (2026-12-09)

- New: automatic answers. With `auto_answer` on, about 10 seconds after a question or follow-up arrives the bridge runs Claude Code in print mode as the receiving project, with read-only bridge tools on that project, and writes the answer in the thread (marked as automatic). If it can't find the answer, it leaves a note and the question stays open. Off by default; logs turns and tokens per run
- New tool: `pending`, every thread still waiting for an answer, across all projects
- `ask`, `reply` and `update_card` now remind a project when threads are waiting for it
- The skill checks the inbox again after asking when an automatic answer is on its way

## 1.1.0 (2026-12-02)

- New: a Claude skill (`skill/project-bridge`) that teaches every project how to use the bridge, with a shared card template and a fallback for when the computer is off
- README and how-to: install the skill as the recommended way to make it automatic

## 1.0.2 (2026-12-02)

- Claude Code chats are now searched in full, not just their last 2.5 MB, so old facts in long chats are found again
- Each chat is parsed once and then only its new lines, so searches stay fast (about 0.1 s on a real 8 MB chat)
- Project discovery reads the start of a chat, so projects whose chats end in long tool output are no longer missed

## 1.0.1 (2026-12-02)

- `ask` now checks that the sender is a known project
- Clearer code in project discovery and the inbox
- How-to: a real way to check the server is running, the exact "Invalid Host header" error, time zone examples
- README: test and license badges, a link to the Spanish guide, the full preferences text
- Neutral example names in tests and config.example.json
- Tested: the Windows task installer, on a real machine

## 1.0.0 (2026-12-02)

First public release.

- Eight MCP tools: list_projects, read_card, search_project, read_file, update_card, ask, inbox, reply
- Projects defined in config.json, plus automatic discovery of Claude Code projects
- Markdown mailbox with reply instructions inside every message
- Secret URL, host checks, folder jail, card backups, content-free activity log
- Windows task and systemd service scripts; how-to in English and Spanish
