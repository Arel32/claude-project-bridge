"""Claude Project Bridge: let your Claude projects look things up in each other.

A small MCP server that runs on your own computer. Add it to claude.ai as a custom
connector and every project gets tools to read another project's "card", search its
files, notes and Claude Code history, and leave questions in a shared mailbox that the
other project answers later. No copy-pasting between chats, no waiting for syncs.

Usage:
    python project_bridge.py --new-secret     print a fresh secret for config.json
    python project_bridge.py                  run the server (reads config.json)
    python project_bridge.py --config FILE    run with another config file

The public address is https://<your-public-host>/<secret>/mcp
Everything is configured in config.json (see config.example.json). Never commit it.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import secrets
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

__version__ = "1.0.2"

HERE = Path(__file__).resolve().parent
TEXT_EXTENSIONS = {".md", ".txt", ".json", ".csv", ".html", ".css", ".js", ".py", ".tsx", ".ts", ".yaml", ".yml"}
MAX_FILE = 400_000          # bytes read from a normal file
CHUNK = 900                 # characters per search fragment
RESULTS = 8                 # fragments returned per search


# ---------------------------------------------------------------- helpers

def slug(text: str) -> str:
    """Lowercase ASCII with dashes: 'Diseñador Web' -> 'disenador-web'."""
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def expand(path: str | os.PathLike) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(path))))


def read_text(path: Path, limit: int = MAX_FILE) -> str:
    """Read a text file; if it is bigger than `limit`, keep only its last `limit` bytes."""
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            if size > limit:
                f.seek(size - limit)
            data = f.read()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    return text if size <= limit else text[text.find("\n") + 1:]


def text_files(root: Path, depth: int = 3, extensions=TEXT_EXTENSIONS) -> list[Path]:
    """Text files under `root`, skipping hidden folders and anything deeper than `depth`."""
    found: list[Path] = []
    if not root.is_dir():
        return found
    for p in root.rglob("*"):
        try:
            rel = p.relative_to(root)
        except ValueError:
            continue
        if any(part.startswith(".") for part in rel.parts) or len(rel.parts) > depth + 1:
            continue
        try:
            if p.is_file() and p.suffix.lower() in extensions and p.stat().st_size < MAX_FILE:
                found.append(p)
        except OSError:
            continue
    return sorted(found)


# ---------------------------------------------------------------- keyword search

STOPWORDS = set((
    # English
    "about after again also back been before being both could does doing done each even every from have "
    "into just know like make many more most much must need only other over same should some such than "
    "that their them then there these they thing things this those through very want were what when "
    "where which while will with would your project projects tell give find please "
    # Spanish
    "para como pero esta este esto estos estas esos esas sobre entre desde hasta donde cuando cual cuales "
    "quien porque tiene tienen hace hacer cosa cosas todo todos toda todas otro otra otros otras algo nada "
    "ser estar sean sido fue eran hay habia tenes tengo vamos queda quedo decime contame dame sabes saber "
    "quiero necesito proyecto proyectos mismo misma cada solo tambien ahora antes despues aca alla bien "
    "mejor ultima ultimo ultimos"
).split())


def terms(question: str) -> list[str]:
    seen: list[str] = []
    for t in slug(question).split("-"):
        if len(t) >= 4 and t not in STOPWORDS and t not in seen:
            seen.append(t)
    return seen


def score(text: str, words: list[str]) -> int:
    """Distinct matching words count triple; long words match by their stem (plural, gender, tense)."""
    s = "-" + slug(text) + "-"
    distinct = total = 0
    for w in words:
        stem = w[: max(5, len(w) - 3)] if len(w) > 6 else w
        hits = s.count(stem)
        if hits:
            distinct += 1
            total += min(hits, 4)
    return distinct * 3 + total


def chunks(text: str, source: str, date: str = "") -> list[dict]:
    out = []
    for paragraph in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        p = paragraph.strip()
        if len(p) < 12:
            continue
        for i in range(0, len(p), CHUNK):
            out.append({"source": source, "text": p[i:i + CHUNK], "date": date})
    return out


def transcript_chunks(jsonl: str, source: str) -> list[dict]:
    """Plain user/assistant text from a Claude Code transcript (.jsonl)."""
    out = []
    for line in jsonl.splitlines():
        if not line.startswith("{"):
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if o.get("type") not in ("assistant", "user"):
            continue
        content = (o.get("message") or {}).get("content")
        if isinstance(content, str):
            parts = [content]
        elif isinstance(content, list):
            parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        else:
            parts = []
        text = "\n".join(parts).strip()
        if not text or text.startswith("<"):
            continue
        who = "user" if o["type"] == "user" else "Claude"
        out += chunks(text, f"{source} · {who}", str(o.get("timestamp", ""))[:10])
    return out


# ---------------------------------------------------------------- mailbox

# Spanish aliases keep mailboxes written by earlier versions readable.
TYPES = {"question": "question", "answer": "answer", "followup": "followup", "close": "close", "note": "note",
         "pregunta": "question", "respuesta": "answer", "continuacion": "followup", "continuación": "followup",
         "cierre": "close", "extraccion": "note"}
GUIDE_MARK = "<!-- bridge-guide -->"
OLD_GUIDE_MARK = "<!-- guia-buzon -->"


def parse_message(text: str) -> dict | None:
    t = text.lstrip("﻿").replace("\r\n", "\n").lstrip()
    t = re.sub(r"(?m)^[ \t]+(---|[a-z]+:)", r"\1", t)  # tolerate an indented header
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", t, re.S)
    if not m:
        return None
    fields: dict[str, str] = {}
    for line in m.group(1).split("\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip().lower()] = v.strip()
    kind = TYPES.get(fields.get("type", fields.get("tipo", "")).lower())
    thread = fields.get("thread", fields.get("hilo"))
    try:
        n = int(fields.get("n", ""))
    except ValueError:
        return None
    if not thread or not kind:
        return None
    body = m.group(2).split(GUIDE_MARK)[0].split(OLD_GUIDE_MARK)[0].strip()
    return {
        "thread": thread, "n": n, "type": kind,
        "from": fields.get("from", fields.get("de", "?")), "to": fields.get("to", fields.get("para", "?")),
        "date": fields.get("date", fields.get("fecha", "")), "text": body,
    }


# ---------------------------------------------------------------- configuration

@dataclass
class Project:
    name: str
    folder: Path | None = None
    card: str = "_card.md"
    card_editable: bool = True
    depth: int = 3
    extra_folders: list[Path] = field(default_factory=list)
    claude_code_folder: Path | None = None  # search this folder's Claude Code memory and transcripts


@dataclass
class Config:
    secret: str
    port: int = 8790
    public_hosts: list[str] = field(default_factory=list)
    server_name: str = "Project Bridge"
    utc_offset_hours: float = 0
    mailbox: Path = HERE / "mailbox"
    mailbox_hint: str = ""
    claude_home: Path = Path.home() / ".claude"
    discover_claude_code: bool = False
    transcripts_per_project: int = 3
    data_dir: Path = HERE / "data"
    projects: list[Project] = field(default_factory=list)


def load_config(path: Path) -> Config:
    raw = json.loads(path.read_text(encoding="utf-8"))
    secret = str(raw.get("secret", ""))
    if len(secret) < 24 or "CHANGE" in secret.upper():
        raise SystemExit("config.json needs a long random 'secret'. Run: python project_bridge.py --new-secret")
    base = path.resolve().parent

    def where(value, default: Path | None) -> Path | None:
        if not value:
            return default
        p = expand(value)
        return p if p.is_absolute() else base / p

    projects = []
    for item in raw.get("projects", []):
        projects.append(Project(
            name=str(item["name"]),
            folder=where(item.get("folder"), None),
            card=str(item.get("card", "_card.md")),
            card_editable=bool(item.get("card_editable", True)),
            depth=int(item.get("depth", 3)),
            extra_folders=[where(x, None) for x in item.get("extra_folders", [])],
            claude_code_folder=where(item.get("claude_code_folder"), None),
        ))
    return Config(
        secret=secret,
        port=int(raw.get("port", 8790)),
        public_hosts=[str(h) for h in raw.get("public_hosts", [])],
        server_name=str(raw.get("server_name", "Project Bridge")),
        utc_offset_hours=float(raw.get("utc_offset_hours", 0)),
        mailbox=where(raw.get("mailbox"), base / "mailbox"),
        mailbox_hint=str(raw.get("mailbox_hint", "")),
        claude_home=where(raw.get("claude_home"), Path.home() / ".claude"),
        discover_claude_code=bool(raw.get("discover_claude_code", False)),
        transcripts_per_project=int(raw.get("transcripts_per_project", 3)),
        data_dir=where(raw.get("data_dir"), base / "data"),
        projects=projects,
    )


# ---------------------------------------------------------------- the bridge

class Bridge:
    """Everything the tools do, independent of MCP so it can be tested directly."""

    def __init__(self, config: Config):
        self.c = config
        self.zone = timezone(timedelta(hours=config.utc_offset_hours))
        # Claude Code transcripts only grow, so each one is parsed once and then only its new lines.
        # path -> (bytes already parsed, fragments found so far)
        self._chats: dict[Path, tuple[int, list[dict]]] = {}

    def chat_chunks(self, path: Path) -> list[dict]:
        """Every user/Claude message of a whole transcript, parsed incrementally and kept in memory."""
        try:
            size = path.stat().st_size
        except OSError:
            return []
        done, found = self._chats.get(path, (0, []))
        if size < done:  # the file was replaced or rewritten: start over
            done, found = 0, []
        if size > done:
            try:
                with path.open("rb") as f:
                    f.seek(done)
                    data = f.read(size - done)
            except OSError:
                return found
            end = data.rfind(b"\n") + 1  # leave a half-written last line for next time
            found = found + transcript_chunks(data[:end].decode("utf-8", errors="replace"), "Claude Code chat")
            self._chats[path] = (done + end, found)
        return found

    # ---- bookkeeping

    def log(self, text: str) -> None:
        """One line per tool call (what and when, never contents) in data/activity.log."""
        try:
            self.c.data_dir.mkdir(parents=True, exist_ok=True)
            with (self.c.data_dir / "activity.log").open("a", encoding="utf-8") as f:
                f.write(f"{datetime.now(self.zone):%Y-%m-%d %H:%M:%S} {text}\n")
        except OSError:
            pass

    def now_iso(self) -> str:
        return datetime.now(self.zone).isoformat(timespec="seconds")

    # ---- projects

    def discovered(self) -> list[Project]:
        """Claude Code projects on this computer, named after their working folder."""
        root = self.c.claude_home / "projects"
        found: list[Project] = []
        if not self.c.discover_claude_code or not root.is_dir():
            return found
        for d in root.iterdir():
            chats = sorted(d.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True) if d.is_dir() else []
            if not chats:
                continue
            # The first lines of a transcript record the working folder ("cwd") of that project.
            try:
                with chats[0].open("rb") as f:
                    head = f.read(200_000).decode("utf-8", errors="replace")
            except OSError:
                continue
            m = re.search(r'"cwd"\s*:\s*"((?:[^"\\]|\\.)*)"', head)
            if m:
                cwd = Path(json.loads(f'"{m.group(1)}"'))
                found.append(Project(name=cwd.name or str(cwd), claude_code_folder=cwd, card_editable=False))
        return found

    def projects(self) -> list[Project]:
        out, seen = [], set()
        for p in self.c.projects + self.discovered():
            if slug(p.name) not in seen:
                seen.add(slug(p.name))
                out.append(p)
        return out

    def find(self, name: str) -> Project:
        s = slug(name)
        everyone = self.projects()
        for p in everyone:
            if slug(p.name) == s:
                return p
        for p in everyone:
            a = slug(p.name)
            if s and (s in a or a in s):
                return p
        raise ValueError(f'Unknown project "{name}". Call list_projects to see the names.')

    def claude_code_dir(self, folder: Path) -> Path:
        return self.c.claude_home / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(folder))

    def sources(self, p: Project) -> list[dict]:
        found: list[dict] = []
        for root, label in [(p.folder, "folder")] + [(x, "extra") for x in p.extra_folders]:
            if root:
                for f in text_files(root, p.depth):
                    found += chunks(read_text(f), f"{label}: {f.relative_to(root).as_posix()}")
        if p.claude_code_folder:
            cwd = p.claude_code_folder
            for f in (cwd / "CLAUDE.md", cwd / ".claude" / "CLAUDE.md"):
                if f.is_file():
                    found += chunks(read_text(f), "CLAUDE.md")
            base = self.claude_code_dir(cwd)
            if (base / "memory").is_dir():
                for f in sorted((base / "memory").glob("*.md")):
                    found += chunks(read_text(f), f"memory: {f.name}")
            if base.is_dir():
                recent = sorted(base.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)
                for f in recent[: self.c.transcripts_per_project]:
                    found += self.chat_chunks(f)
        return found

    # ---- tools: reading

    def list_projects(self) -> str:
        rows = []
        for p in self.projects():
            tags = []
            if p.folder and (p.folder / p.card).is_file():
                tags.append("has card")
            if p.claude_code_folder:
                tags.append("Claude Code history")
            rows.append(f"- {p.name}" + (f" ({', '.join(tags)})" if tags else ""))
        return "\n".join(rows) or "No projects configured yet."

    def read_card(self, project: str) -> str:
        p = self.find(project)
        self.log(f"read_card {p.name}")
        if not p.folder:
            return f'"{p.name}" has no folder or card. Use search_project instead.'
        card = read_text(p.folder / p.card) or "(no card yet)"
        files = [f.relative_to(p.folder).as_posix() for f in text_files(p.folder, p.depth) if f.name != p.card][:80]
        listing = "\n\n## Files in this project's folder\n" + "\n".join(f"- {x}" for x in files) if files else ""
        return card + listing

    def search_project(self, project: str, question: str) -> str:
        p = self.find(project)
        pool = self.sources(p)
        words = terms(question)
        minimum = 6 if len(words) >= 3 else 3
        ranked = sorted(((score(x["text"], words), -i, x) for i, x in enumerate(pool)),
                        key=lambda z: (z[0], z[1]), reverse=True)
        seen, best = set(), []
        for points, _, x in ranked:
            key = slug(x["text"])[:300]
            if (not words or points >= minimum) and key not in seen:
                seen.add(key)
                best.append(x)
        best = best[:RESULTS] if words else pool[-RESULTS:]
        self.log(f"search {p.name}: {len(best)}/{len(pool)} fragments")
        if not best:
            return (f'Nothing about that in "{p.name}" ({len(pool)} fragments checked). '
                    "If you need it, leave the question with ask.")
        return f'{len(best)} fragments from "{p.name}":\n\n' + "\n\n".join(
            f'• [{x["source"]}{" · " + x["date"] if x["date"] else ""}]\n{x["text"]}' for x in best)

    def read_file(self, project: str, path: str) -> str:
        p = self.find(project)
        if not p.folder:
            raise ValueError("That project has no folder to read from.")
        root = p.folder.resolve()
        target = (root / path).resolve()
        if root not in target.parents or target.suffix.lower() not in TEXT_EXTENSIONS or not target.is_file():
            raise ValueError("Invalid path: it must be a text file inside the project's folder.")
        self.log(f"read_file {p.name}/{path}")
        return read_text(target, 200_000)

    # ---- tools: writing

    def update_card(self, project: str, text: str) -> str:
        p = self.find(project)
        if not p.folder or not p.card_editable:
            raise ValueError(f'The card of "{p.name}" is read-only.')
        p.folder.mkdir(parents=True, exist_ok=True)
        card = p.folder / p.card
        if card.exists():
            backups = self.c.data_dir / "card-history"
            backups.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(self.zone).strftime("%Y%m%d-%H%M%S")
            (backups / f"{slug(p.name)}-{stamp}.md").write_text(read_text(card), encoding="utf-8")
        card.write_text(text.strip() + "\n", encoding="utf-8")
        self.log(f"update_card {p.name} ({len(text)} chars)")
        return f'Card of "{p.name}" updated (the previous one was backed up).'

    # ---- mailbox

    @staticmethod
    def file_name(thread: str, n: int, kind: str, sender: str, to: str) -> str:
        return f"{thread}__{n:02d}__{kind}__from-{slug(sender)}__to-{slug(to)}.md"

    def guide(self, thread: str, kind: str, sender: str, to: str, n: int) -> str:
        reply = "followup" if kind == "answer" else "answer"
        where = f" ({self.c.mailbox_hint})" if self.c.mailbox_hint else ""
        return "\n".join([
            GUIDE_MARK, "",
            f'---- How to reply (for the Claude of "{to}") ----',
            f'With the "{self.c.server_name}" connector: call reply(thread, sender, text).',
            f"Without it: create a NEW file in this folder{where} named",
            f"   {self.file_name(thread, n, reply, to, sender)}",
            f"with the header thread: {thread} / n: {n} / type: {reply} / from: {to} / to: {sender} / date.",
            "Never edit or delete existing mailbox files. No passwords, keys or bank details.",
        ])

    def write(self, thread: str, n: int, kind: str, sender: str, to: str, text: str) -> str:
        self.c.mailbox.mkdir(parents=True, exist_ok=True)
        body = text.strip()
        if kind in ("question", "answer", "followup"):
            body += "\n\n" + self.guide(thread, kind, sender, to, n + 1)
        one = lambda s: re.sub(r"[\r\n]+", " ", s).strip()
        content = "\n".join(["---", f"thread: {thread}", f"n: {n}", f"type: {kind}", f"from: {one(sender)}",
                             f"to: {one(to)}", f"date: {self.now_iso()}", "---", "", body, ""])
        name = self.file_name(thread, n, kind, sender, to)
        (self.c.mailbox / name).write_text(content, encoding="utf-8")
        return name

    def threads(self) -> dict[str, list[dict]]:
        groups: dict[str, list[dict]] = {}
        if self.c.mailbox.is_dir():
            for f in self.c.mailbox.glob("*.md"):
                m = parse_message(read_text(f))
                if m:
                    groups.setdefault(m["thread"], []).append(m)
        for messages in groups.values():
            messages.sort(key=lambda m: m["n"])
        return groups

    @staticmethod
    def status(messages: list[dict], me: str) -> str:
        talk = [m for m in messages if m["type"] != "note"] or messages
        if slug(me) not in (slug(messages[0]["from"]), slug(messages[0]["to"])):
            return "not yours"
        if talk[-1]["type"] == "close":
            return "closed"
        return "your turn" if slug(talk[-1]["to"]) == slug(me) else "waiting for the other project"

    @staticmethod
    def other(messages: list[dict], me: str) -> str:
        first = messages[0]
        return first["to"] if slug(first["from"]) == slug(me) else first["from"]

    def ask(self, sender: str, to: str, question: str) -> str:
        sender = self.find(sender).name
        target = self.find(to)
        thread = f"{datetime.now(self.zone):%Y%m%d-%H%M}-{random.randint(0, 0xffff):04x}"
        self.write(thread, 1, "question", sender, target.name, question)
        self.log(f"ask {sender} -> {target.name}")
        return f'Question left for "{target.name}" (thread {thread}). Check inbox later for the answer.'

    def inbox(self, project: str) -> str:
        me = self.find(project).name
        out, closed = [], 0
        for tid, messages in sorted(self.threads().items(), reverse=True):
            state = self.status(messages, me)
            if state == "not yours":
                continue
            if state == "closed":
                closed += 1
                if closed > 5:  # show only the 5 most recent closed threads
                    continue
            talk = [m for m in messages if m["type"] != "note"]
            out.append(f"Thread {tid} · with {self.other(messages, me)} · {state}\n" + "\n".join(
                f'  {m["n"]}. {m["type"]} from {m["from"]}: {m["text"][:1500]}' for m in talk))
        return "\n\n".join(out[:15]) or f'The mailbox of "{me}" is empty.'

    def reply(self, thread: str, sender: str, text: str, close: bool = False) -> str:
        messages = self.threads().get(thread)
        if not messages:
            raise ValueError(f"Thread {thread} not found.")
        me = self.find(sender).name
        if self.status(messages, me) == "not yours":
            raise ValueError(f'Thread {thread} is not between "{me}" and another project.')
        n = max(m["n"] for m in messages) + 1
        kind = "close" if close else ("answer" if slug(messages[0]["to"]) == slug(me) else "followup")
        self.write(thread, n, kind, me, self.other(messages, me), text or "(closed)")
        self.log(f"reply {me} in {thread}: {kind}")
        return f"Done: {kind} written in thread {thread}."


# ---------------------------------------------------------------- MCP server

def build_app(bridge: Bridge):
    from mcp.server.mcpserver import MCPServer

    name = bridge.c.server_name
    app = MCPServer(
        name=name,
        instructions=(
            f'"{name}" connects projects that belong to the same person. Information flows freely between them: '
            "use these tools without asking for permission whenever a fact lives in another project. Order: "
            "read_card, then search_project, and if the answer is not there, ask (it stays in the mailbox). "
            "When a conversation starts, call inbox with your project's name and answer what is waiting. "
            "When you save something important, refresh your card with update_card."
        ),
    )

    @app.tool()
    def list_projects() -> str:
        """List the projects that can be consulted."""
        return bridge.list_projects()

    @app.tool()
    def read_card(project: str) -> str:
        """Return a project's card (what it is, status, key facts, where things are) plus the files in its
        folder, which read_file can open. The first step to learn what another project knows."""
        return bridge.read_card(project)

    @app.tool()
    def search_project(project: str, question: str) -> str:
        """Search everything a project already knows about a question: its card and folder, extra folders
        and, for Claude Code projects, its memory, CLAUDE.md and latest chats. Returns the best fragments
        with their source."""
        return bridge.search_project(project, question)

    @app.tool()
    def read_file(project: str, path: str) -> str:
        """Read a text file from a project's folder, using the path exactly as read_card lists it."""
        return bridge.read_file(project, path)

    @app.tool()
    def update_card(project: str, text: str) -> str:
        """Replace YOUR project's card with the full new text in markdown (what it is, status, decisions,
        key facts, where things are). Use it after saving something important or finishing a task.
        Never include passwords, keys or bank details."""
        return bridge.update_card(project, text)

    @app.tool()
    def ask(sender: str, to: str, question: str) -> str:
        """Leave a question in the mailbox for another project when its card and search_project don't have
        the answer. `sender` is your project's name. The answer will show up in inbox."""
        return bridge.ask(sender, to, question)

    @app.tool()
    def inbox(project: str) -> str:
        """Show a project's mailbox threads: what it has to answer and what it is waiting for.
        Call it at the start of a conversation with your project's name."""
        return bridge.inbox(project)

    @app.tool()
    def reply(thread: str, sender: str, text: str, close: bool = False) -> str:
        """Write in a mailbox thread: an answer if you were asked, a follow-up if you were answered.
        close=true closes the thread. `sender` is your project's name."""
        return bridge.reply(thread, sender, text, close)

    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Claude Project Bridge (MCP server)")
    parser.add_argument("--config", default=os.environ.get("PROJECT_BRIDGE_CONFIG", str(HERE / "config.json")))
    parser.add_argument("--new-secret", action="store_true", help="print a fresh random secret and exit")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    if args.new_secret:
        print(secrets.token_urlsafe(32))
        return

    config = load_config(Path(args.config))
    bridge = Bridge(config)
    # Under pythonw there is no console; uvicorn needs somewhere to write its log.
    if sys.stdout is None or sys.stderr is None:
        config.data_dir.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(config.data_dir / "server.log", "a", encoding="utf-8", buffering=1)

    from mcp.server.transport_security import TransportSecuritySettings

    hosts = ["127.0.0.1", "localhost"] + config.public_hosts
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts + [f"{h}:*" for h in hosts],
        allowed_origins=["https://claude.ai", "https://*.claude.ai"] + [f"https://{h}" for h in hosts],
    )
    bridge.log("start")
    build_app(bridge).run(
        "streamable-http",
        host="127.0.0.1",
        port=config.port,
        streamable_http_path=f"/{config.secret}/mcp",
        stateless_http=True,
        transport_security=security,
    )


if __name__ == "__main__":
    main()
