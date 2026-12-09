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
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

__version__ = "1.3.1"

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
class ProjectsRoot:
    """A folder whose subfolders are projects, so new projects show up without editing the config."""
    folder: Path
    card: str = "_card.md"
    depth: int = 3
    skip_prefixes: tuple[str, ...] = ("_", ".")


@dataclass
class AutoAnswer:
    """Answer mailbox questions on their own: a few seconds after a question arrives, the bridge runs
    Claude Code in print mode as the receiving project, with read-only access to that project."""
    enabled: bool = False
    command: str = "claude"          # the Claude Code command, or its full path
    model: str = "sonnet"
    delay_seconds: float = 10
    timeout_seconds: float = 300
    max_turns: int = 12
    max_parallel: int = 2
    max_per_thread: int = 3          # automatic answers per thread, so two bots never loop
    label: str = "Automatic answer, written from this project's card and files."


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
    projects_roots: list[ProjectsRoot] = field(default_factory=list)
    auto_answer: AutoAnswer = field(default_factory=AutoAnswer)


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
    roots = []
    for item in raw.get("projects_roots", []):
        item = {"folder": item} if isinstance(item, str) else item
        roots.append(ProjectsRoot(
            folder=where(item["folder"], None),
            card=str(item.get("card", "_card.md")),
            depth=int(item.get("depth", 3)),
            skip_prefixes=tuple(item.get("skip_prefixes", ["_", "."])),
        ))
    a = raw.get("auto_answer") or {}
    defaults = AutoAnswer()
    auto = AutoAnswer(
        enabled=bool(a.get("enabled", False)),
        command=str(a.get("command", defaults.command)),
        model=str(a.get("model", defaults.model)),
        delay_seconds=float(a.get("delay_seconds", defaults.delay_seconds)),
        timeout_seconds=float(a.get("timeout_seconds", defaults.timeout_seconds)),
        max_turns=int(a.get("max_turns", defaults.max_turns)),
        max_parallel=max(1, int(a.get("max_parallel", defaults.max_parallel))),
        max_per_thread=int(a.get("max_per_thread", defaults.max_per_thread)),
        label=str(a.get("label", defaults.label)),
    )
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
        projects_roots=roots,
        auto_answer=auto,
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
        self._slots = threading.Semaphore(config.auto_answer.max_parallel)
        self._busy: set[str] = set()       # threads being answered right now
        self._lock = threading.Lock()
        self._flags: set[str] | None = None  # options this Claude Code version understands
        self._scopes: dict[str, str] = {}   # token of a running automatic answer -> the only project it may read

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
                if self.responder_dir() in (cwd, *cwd.parents):
                    continue  # chats of the automatic answerer itself
                found.append(Project(name=cwd.name or str(cwd), claude_code_folder=cwd, card_editable=False))
        return found

    def from_roots(self) -> list[Project]:
        """Every subfolder of a projects root is a project named after the folder."""
        found: list[Project] = []
        for r in self.c.projects_roots:
            if not r.folder or not r.folder.is_dir():
                continue
            try:
                subs = sorted(d for d in r.folder.iterdir() if d.is_dir())
            except OSError:
                continue
            for d in subs:
                if not d.name.startswith(r.skip_prefixes):
                    found.append(Project(name=d.name, folder=d, card=r.card, depth=r.depth))
        return found

    def projects(self) -> list[Project]:
        out, seen = [], set()
        # A folder already used by a configured project, even as an extra folder, is not a project of its own.
        taken = {f.resolve() for p in self.c.projects for f in [p.folder, *p.extra_folders] if f}
        roots = [p for p in self.from_roots() if p.folder.resolve() not in taken]
        for p in self.c.projects + roots + self.discovered():
            if slug(p.name) not in seen:
                seen.add(slug(p.name))
                out.append(p)
        return out

    def find(self, name: str, register: bool = False) -> Project:
        s = slug(name)
        everyone = self.projects()
        for p in everyone:
            if slug(p.name) == s:
                return p
        if register:
            made = self.register(name)
            if made:
                return made
        for p in everyone:
            a = slug(p.name)
            if s and (s in a or a in s):
                return p
        raise ValueError(f'Unknown project "{name}". Call list_projects to see the names.')

    def register(self, name: str) -> Project | None:
        """Create the folder of a new project in the first projects root, so it joins the list."""
        clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip().strip(".")
        if not self.c.projects_roots or not clean or clean.startswith(self.c.projects_roots[0].skip_prefixes):
            return None
        r = self.c.projects_roots[0]
        folder = r.folder / clean
        folder.mkdir(parents=True, exist_ok=True)
        self.log(f"register {clean}")
        return Project(name=clean, folder=folder, card=r.card, depth=r.depth)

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
        p = self.find(project, register=True)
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

    def waiting(self, project: str) -> list[str]:
        """Threads where it is this project's turn to write."""
        me = self.find(project).name
        return [t for t, msgs in self.threads().items() if self.status(msgs, me) == "your turn"]

    def reminder(self, project: str) -> str:
        """A line added to tool results so a project notices questions waiting for it."""
        try:
            n = len(self.waiting(project))
        except ValueError:
            return ""
        if not n:
            return ""
        return (f'\n\n📬 "{self.find(project).name}" has {n} mailbox thread(s) waiting for its answer. '
                "Call inbox with this project's name and reply.")

    def pending(self) -> str:
        """Every thread, across all projects, that is waiting for someone's answer."""
        rows = []
        for tid, messages in sorted(self.threads().items()):
            talk = [m for m in messages if m["type"] != "note"] or messages
            last = talk[-1]
            if last["type"] == "close":
                continue
            rows.append(f'- Thread {tid}: {last["to"]} has to answer {last["from"]} '
                        f'({last["type"]}, {last["date"][:16]})')
        return "\n".join(rows) or "Nothing pending: every thread is answered or closed."

    def ask(self, sender: str, to: str, question: str) -> str:
        sender = self.find(sender, register=True).name
        target = self.find(to)
        thread = f"{datetime.now(self.zone):%Y%m%d-%H%M}-{random.randint(0, 0xffff):04x}"
        self.write(thread, 1, "question", sender, target.name, question)
        self.log(f"ask {sender} -> {target.name}")
        auto = self.schedule_answer(thread)
        later = (f' "{target.name}" will try to answer on its own in about a minute; check inbox then.'
                 if auto else " Check inbox later for the answer.")
        return f'Question left for "{target.name}" (thread {thread}).' + later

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
            shown = [m for m in messages if m["type"] != "note" or m["text"].startswith("[auto-answer]")]
            out.append(f"Thread {tid} · with {self.other(messages, me)} · {state}\n" + "\n".join(
                f'  {m["n"]}. {m["type"]} from {m["from"]}: {m["text"][:1500]}' for m in shown))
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
        if kind == "followup":
            self.schedule_answer(thread)
        return f"Done: {kind} written in thread {thread}."

    # ---- automatic answers

    def scope(self, headers) -> str | None:
        """The only project a request may read, when it comes from an automatic answer."""
        token = (headers or {}).get("x-bridge-scope") if headers is not None else None
        if not token:
            return None
        if token not in self._scopes:
            raise ValueError("This automatic answer has ended.")
        return self._scopes[token]

    def check_scope(self, scope: str | None, project: str) -> None:
        if scope is not None and slug(self.find(project).name) != slug(scope):
            raise ValueError(f'An automatic answer can only read its own project, "{scope}".')

    def responder_dir(self) -> Path:
        return self.c.data_dir / "auto-answer"

    def schedule_answer(self, thread: str) -> bool:
        """Answer `thread` in the background after a short delay. Returns whether it was scheduled."""
        if not self.c.auto_answer.enabled:
            return False
        timer = threading.Timer(self.c.auto_answer.delay_seconds, self._answer_safely, args=(thread,))
        timer.daemon = True
        timer.start()
        return True

    def _answer_safely(self, thread: str) -> None:
        try:
            self.answer_now(thread)
        except Exception as e:  # never let a background answer take the server down
            self.log(f"auto-answer {thread}: error {type(e).__name__}")

    def claude_flags(self, exe: str) -> set[str]:
        """Which optional command-line options this Claude Code version supports."""
        if self._flags is None:
            try:
                text = subprocess.run([exe, "--help"], capture_output=True, text=True, timeout=30,
                                      encoding="utf-8", errors="replace", **self.no_window()).stdout
            except (OSError, subprocess.SubprocessError):
                text = ""
            self._flags = {f for f in ("--tools", "--no-session-persistence", "--strict-mcp-config", "--max-turns")
                           if f in text}
        return self._flags

    @staticmethod
    def no_window() -> dict:
        return {"creationflags": 0x08000000} if os.name == "nt" else {}  # CREATE_NO_WINDOW

    def prompt(self, me: str, other: str, thread: str, talk: list[dict]) -> str:
        history = "\n\n".join(f'[{m["type"]} from {m["from"]}]\n{m["text"]}' for m in talk)
        return "\n".join([
            f'You are the Claude of the project "{me}". The project "{other}" wrote to you through the '
            f'"{self.c.server_name}" mailbox (thread {thread}). Answer it now, on your own.',
            "",
            "The conversation so far:",
            history,
            "",
            "How to answer:",
            f'1. Use only the bridge tools on YOUR project: read_card("{me}"), then search_project("{me}", ...) '
            "with a few different keywords, and read_file for the files that look relevant.",
            "2. Answer with facts you actually found, saying where each one comes from. Never guess or invent.",
            "3. Write in the same language as the question. Be brief and concrete.",
            "4. Your final message is the answer itself and nothing else: it goes straight into the mailbox.",
            "5. If what you found is not enough to answer, your whole final message must be exactly NO_ANSWER.",
        ])

    def answer_now(self, thread: str) -> str:
        """Run Claude Code as the project whose turn it is in `thread` and write its answer."""
        a = self.c.auto_answer
        with self._lock:
            if thread in self._busy:
                return "busy"
            self._busy.add(thread)
        try:
            with self._slots:
                messages = self.threads().get(thread)
                if not messages:
                    return "missing"
                talk = [m for m in messages if m["type"] != "note"]
                last = talk[-1]
                if last["type"] in ("close", "answer"):
                    return "nothing to answer"
                me, other = self.find(last["to"]).name, last["from"]
                tries = sum(1 for m in messages if m["type"] == "note" and m["text"].startswith("[auto-answer]"))
                done = sum(1 for m in talk if a.label in m["text"])
                if tries + done >= a.max_per_thread:
                    return "limit reached"
                result = self.run_claude(me, other, thread, talk)
                n = max(m["n"] for m in messages) + 1
                answer = (result.get("result") or "").strip()
                cost = result.get("cost", "")
                if result.get("error") or not answer or answer.strip(" .`*\"'") == "NO_ANSWER":
                    why = result.get("error") or "no answer found in the project's card and files"
                    self.write(thread, n, "note", me, other,
                               f"[auto-answer] {why}. The question stays open for when the project is opened.")
                    self.log(f"auto-answer {me} in {thread}: open ({why}) {cost}".rstrip())
                    return "open"
                self.write(thread, n, "answer", me, other, f"{answer}\n\n_({a.label})_")
                self.log(f"auto-answer {me} in {thread}: answered {cost}".rstrip())
                return "answered"
        finally:
            with self._lock:
                self._busy.discard(thread)

    def run_claude(self, me: str, other: str, thread: str, talk: list[dict]) -> dict:
        """One read-only Claude Code run in print mode. Returns {result, cost} or {error}."""
        a = self.c.auto_answer
        exe = shutil.which(a.command) or (a.command if Path(a.command).is_file() else None)
        if not exe:
            return {"error": f'Claude Code command "{a.command}" not found'}
        work = self.responder_dir()
        work.mkdir(parents=True, exist_ok=True)
        tools = [f"mcp__bridge__{t}" for t in ("read_card", "search_project", "read_file")]
        token = secrets.token_urlsafe(24)
        self._scopes[token] = me
        mcp = work / f"mcp-{token[:8]}.json"
        mcp.write_text(json.dumps({"mcpServers": {"bridge": {
            "type": "http", "url": f"http://127.0.0.1:{self.c.port}/{self.c.secret}/mcp",
            "headers": {"X-Bridge-Scope": token}}}}), encoding="utf-8")
        try:
            os.chmod(mcp, 0o600)
        except OSError:
            pass
        flags = self.claude_flags(exe)
        cmd = [exe, "-p", "--output-format", "json", "--model", a.model, "--mcp-config", str(mcp),
               "--allowedTools", ",".join(tools),
               "--disallowedTools", "Bash,Edit,Write,NotebookEdit,WebFetch,WebSearch,Task"]
        if "--strict-mcp-config" in flags:
            cmd.append("--strict-mcp-config")
        if "--tools" in flags and not exe.lower().endswith((".cmd", ".bat")):  # batch files drop empty args
            cmd += ["--tools", ""]
        if "--no-session-persistence" in flags:
            cmd.append("--no-session-persistence")
        if "--max-turns" in flags:
            cmd += ["--max-turns", str(a.max_turns)]
        try:
            done = subprocess.run(cmd, input=self.prompt(me, other, thread, talk), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", cwd=work, timeout=a.timeout_seconds,
                                  **self.no_window())
        except subprocess.TimeoutExpired:
            return {"error": f"Claude Code took longer than {a.timeout_seconds:g} s"}
        except OSError as e:
            return {"error": f"could not start Claude Code ({type(e).__name__})"}
        finally:
            self._scopes.pop(token, None)
            try:
                mcp.unlink()
            except OSError:
                pass
        out = None
        for candidate in (done.stdout.strip(), (done.stdout.strip().splitlines() or [""])[-1]):
            try:
                out = json.loads(candidate)
                break
            except ValueError:
                continue
        if not isinstance(out, dict):
            return {"error": f"Claude Code failed (exit {done.returncode})"}
        if out.get("is_error") or out.get("subtype", "success") != "success":
            why = out.get("terminal_reason") or out.get("subtype") or "error"
            hint = " — is Claude Code logged in on this computer?" if why == "api_error" else ""
            return {"error": f"Claude Code stopped ({why}){hint}"}
        u = out.get("usage") or {}
        tokens_in = sum(int(u.get(k) or 0) for k in
                        ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        cost = (f'[{out.get("num_turns", "?")} turns, {tokens_in} tokens in, {u.get("output_tokens", 0)} out, '
                f'~{float(out.get("total_cost_usd") or 0):.3f} USD at API prices]')
        return {"result": str(out.get("result", "")), "cost": cost}


# ---------------------------------------------------------------- MCP server

def build_app(bridge: Bridge):
    from mcp.server.mcpserver import Context, MCPServer

    globals()["Context"] = Context  # the tool annotations below are strings and are resolved here

    def scope(ctx) -> str | None:
        try:
            headers = ctx.request_context.request.headers
        except Exception:
            headers = None
        return bridge.scope(headers)

    def own_only(ctx) -> None:
        if scope(ctx) is not None:
            raise ValueError("An automatic answer can only read its own project.")

    name = bridge.c.server_name
    app = MCPServer(
        name=name,
        instructions=(
            f'"{name}" connects projects that belong to the same person. Information flows freely between them: '
            "use these tools without asking for permission whenever a fact lives in another project. Order: "
            "read_card, then search_project, and if the answer is not there, ask (it stays in the mailbox). "
            "When a conversation starts, call inbox with your project's name and answer what is waiting. "
            "Answers marked as automatic were written by the bridge from the project's card and files. "
            "When you save something important, refresh your card with update_card."
        ),
    )

    @app.tool()
    def list_projects(ctx: Context) -> str:
        """List the projects that can be consulted."""
        own_only(ctx)
        return bridge.list_projects()

    @app.tool()
    def read_card(project: str, ctx: Context) -> str:
        """Return a project's card (what it is, status, key facts, where things are) plus the files in its
        folder, which read_file can open. The first step to learn what another project knows."""
        bridge.check_scope(scope(ctx), project)
        return bridge.read_card(project)

    @app.tool()
    def search_project(project: str, question: str, ctx: Context) -> str:
        """Search everything a project already knows about a question: its card and folder, extra folders
        and, for Claude Code projects, its memory, CLAUDE.md and latest chats. Returns the best fragments
        with their source."""
        bridge.check_scope(scope(ctx), project)
        return bridge.search_project(project, question)

    @app.tool()
    def read_file(project: str, path: str, ctx: Context) -> str:
        """Read a text file from a project's folder, using the path exactly as read_card lists it."""
        bridge.check_scope(scope(ctx), project)
        return bridge.read_file(project, path)

    @app.tool()
    def update_card(project: str, text: str, ctx: Context) -> str:
        """Replace YOUR project's card with the full new text in markdown (what it is, status, decisions,
        key facts, where things are). Use it after saving something important or finishing a task.
        Never include passwords, keys or bank details."""
        own_only(ctx)
        return bridge.update_card(project, text) + bridge.reminder(project)

    @app.tool()
    def ask(sender: str, to: str, question: str, ctx: Context) -> str:
        """Leave a question in the mailbox for another project when its card and search_project don't have
        the answer. `sender` is your project's name. The answer will show up in inbox."""
        own_only(ctx)
        return bridge.ask(sender, to, question) + bridge.reminder(sender)

    @app.tool()
    def inbox(project: str, ctx: Context) -> str:
        """Show a project's mailbox threads: what it has to answer and what it is waiting for.
        Call it at the start of a conversation with your project's name."""
        own_only(ctx)
        return bridge.inbox(project)

    @app.tool()
    def reply(thread: str, sender: str, text: str, close: bool = False, *, ctx: Context) -> str:
        """Write in a mailbox thread: an answer if you were asked, a follow-up if you were answered.
        close=true closes the thread. `sender` is your project's name."""
        own_only(ctx)
        return bridge.reply(thread, sender, text, close) + bridge.reminder(sender)

    @app.tool()
    def pending(ctx: Context) -> str:
        """List every mailbox thread, across all projects, that is still waiting for an answer, and who
        has to write next. Use it to see what is stuck."""
        own_only(ctx)
        return bridge.pending()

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
    bridge.log("start" + (" (auto-answer on)" if config.auto_answer.enabled else ""))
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
