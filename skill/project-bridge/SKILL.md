---
name: project-bridge
description: "Get information from another of the user's projects without asking them, through the Claude Project Bridge connector, and keep this project's card up to date. Use when the user says \"project X has that\", \"ask Y\", \"go get it from Z\", whenever a fact lives in another project, at the start of a conversation (check the inbox), and after saving something important or finishing a task (update the card)."
---

# Project bridge

All the projects belong to the same person, and information flows freely between them. Never ask the user to copy, paste or open another project: get the information yourself. They only need the answer, not the story of how you found it.

The connector's name is whatever the user called it when adding it to claude.ai (the README suggests "My Projects").

## 1. Getting a fact from another project

Use the connector in this order, and stop as soon as you have the answer:

1. `read_card(project)`: the project's card (what it is, status, decisions, key facts, where things are) plus the files in its folder.
2. `read_file(project, path)`: when the card points to a file that has the answer.
3. `search_project(project, question)`: keyword search across its folder, extra folders and, for Claude Code projects, its memory and chats. Use specific words ("lamp margin 2026", not "how much do we make").
4. `ask(sender=<this project>, to=<project>, question=...)`: when the answer isn't anywhere. Make the question self-contained. Carry on with what you can and tell the user in one line that the question is waiting. If the result says the other project will answer on its own, check `inbox(<this project>)` again a minute later in the same conversation and use the answer.

**Before asking the user for a fact, look for it yourself.** If something is missing to finish the job (a cost, a price, a rule), run `search_project` on the projects that could have it, including a notes or vault project, even if the user didn't name them. Only if it isn't anywhere, ask the user, and say where you looked.

Project names are matched loosely. If unsure, call `list_projects`.

When you use the fact, say briefly where it came from ("according to the Pricing card…"). If it looks outdated or contradicts another source, flag it with "?".

## 2. At the start of a conversation

Call `inbox(<this project>)`. For every thread marked "your turn":
- If you were asked something: answer with `reply(thread, sender=<this project>, text=...)`, with concrete facts and file paths.
- If you were answered: use the answer. If it's enough, close the thread with `reply(..., close=true)`; if not, ask a follow-up.

Do the same whenever a tool result says threads are waiting for this project, even in the middle of another task. Answers marked as automatic were written by the bridge from a project's card and files: use them like any other answer.

Don't bring up the mailbox with the user unless something needs their decision.

## 3. Keeping this project's card up to date

Whenever you save something to the project's memory, finish a task or a key fact changes, replace the card with `update_card(<this project>, full text)`. Always send the whole text, in this shape:

```markdown
# <Project> card

What it is: <one or two lines>.
Updated: <YYYY-MM-DD>

## Status
- <what is going on now, what is missing>

## Decisions
- <decision> (<date>)

## Key facts
- <numbers, prices, names, accounts, criteria: anything another project might need>

## Where things are
- <file or folder>: <what it holds>
```

Card rules:
- Short and to the point: under a page. Mark unknowns with "?".
- Never include passwords, keys, tokens or bank details.
- Don't drop decisions that still apply; when one changes, replace it and update its date.

## 4. When the connector doesn't answer

The computer running the bridge may be off. If the user keeps the cards and mailbox in a synced folder (Google Drive, Dropbox, OneDrive) and you have that connector:
1. Read the card: `<synced folder>/<project>/<card file>`.
2. If it isn't there, leave the question as a NEW file in the mailbox folder. Every mailbox message ends with instructions on how to write the reply.

Never edit or delete mailbox files. If there's no other way in, tell the user in one line which fact is missing and from which project.

## Don'ts
- Don't ask the user for permission to consult another project: setting up the bridge already gave it.
- Don't ask them to check, copy or paste anything you can get yourself, or for a fact that lives in another project.
- Don't write another project's card: each project keeps its own.
