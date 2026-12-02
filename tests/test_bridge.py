"""Tests for Claude Project Bridge. Run with:  python -m unittest   (or pytest)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import project_bridge as pb  # noqa: E402


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.root = root
        (root / "blog").mkdir()
        (root / "blog" / "_card.md").write_text("# Garden blog\nThe blog is built with a static site generator.\n", encoding="utf-8")
        (root / "blog" / "notes.md").write_text("Newsletter goes out every Friday.\n", encoding="utf-8")
        (root / "shop").mkdir()
        (root / "shop" / "_card.md").write_text(
            "# Bike shop\n\nThe city bike sells for 450 USD and costs 300 USD, a 33% margin.\n", encoding="utf-8")
        (root / "vault").mkdir()
        (root / "vault" / "INDEX.md").write_text("# Index\n- Brand colors live in Brand.md\n", encoding="utf-8")
        (root / "secret.txt").write_text("outside", encoding="utf-8")

        # A fake Claude Code project with memory and one chat.
        cwd = root / "code" / "my-app"
        cwd.mkdir(parents=True)
        (cwd / "CLAUDE.md").write_text("Deploy with the staging script before production.\n", encoding="utf-8")
        home = root / "claude-home"
        cc = home / "projects" / pb.re.sub(r"[^A-Za-z0-9]", "-", str(cwd))
        (cc / "memory").mkdir(parents=True)
        (cc / "memory" / "db.md").write_text("The database backups run nightly at 3am.\n", encoding="utf-8")
        line = {"type": "user", "cwd": str(cwd), "timestamp": "2026-12-01T10:00:00",
                "message": {"content": "Remember the invoice generator uses template v2."}}
        (cc / "chat.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")

        cfg = {
            "secret": "x" * 40,
            "projects": [
                {"name": "Garden blog", "folder": str(root / "blog")},
                {"name": "Bike shop", "folder": str(root / "shop")},
                {"name": "Second brain", "folder": str(root / "vault"), "card": "INDEX.md", "card_editable": False},
            ],
            "mailbox": str(root / "mailbox"),
            "data_dir": str(root / "data"),
            "claude_home": str(home),
            "discover_claude_code": True,
        }
        (root / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        self.bridge = pb.Bridge(pb.load_config(root / "config.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_rejects_weak_secret(self):
        bad = self.root / "bad.json"
        bad.write_text(json.dumps({"secret": "CHANGE-ME"}), encoding="utf-8")
        with self.assertRaises(SystemExit):
            pb.load_config(bad)

    def test_lists_configured_and_discovered_projects(self):
        listing = self.bridge.list_projects()
        for name in ("Garden blog", "Bike shop", "Second brain", "my-app"):
            self.assertIn(name, listing)
        self.assertIn("Claude Code history", listing)

    def test_fuzzy_project_names(self):
        self.assertEqual(self.bridge.find("bike").name, "Bike shop")
        self.assertEqual(self.bridge.find("garden").name, "Garden blog")
        with self.assertRaises(ValueError):
            self.bridge.find("nonexistent")

    def test_read_card_lists_files(self):
        card = self.bridge.read_card("Garden blog")
        self.assertIn("static site generator", card)
        self.assertIn("notes.md", card)

    def test_search_finds_the_fact(self):
        out = self.bridge.search_project("Bike shop", "what is the margin of the city bike?")
        self.assertIn("33%", out)

    def test_search_claude_code_memory_and_chats(self):
        self.assertIn("nightly", self.bridge.search_project("my-app", "when do database backups run"))
        self.assertIn("template v2", self.bridge.search_project("my-app", "invoice generator template"))
        self.assertIn("staging", self.bridge.search_project("my-app", "deploy staging production"))

    def chat_file(self):
        return next((self.root / "claude-home" / "projects").glob("*/chat.jsonl"))

    def test_search_finds_old_facts_in_long_chats(self):
        chat = self.chat_file()
        filler = json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_result", "content": "x" * 5000}]}}) + "\n"
        with chat.open("a", encoding="utf-8") as f:
            f.write(filler * 700)  # ~3.5 MB of tool output after the fact
        self.assertGreater(chat.stat().st_size, 3_000_000)
        self.assertIn("template v2", self.bridge.search_project("my-app", "invoice generator template"))

    def test_growing_chat_is_read_incrementally(self):
        chat = self.chat_file()
        self.bridge.search_project("my-app", "invoice generator template")  # first full read
        line = {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "The release train leaves on Thursdays."}]}}
        with chat.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
            f.write('{"type": "user", "message": {"content": "half-written')  # no newline yet
        out = self.bridge.search_project("my-app", "release train thursdays")
        self.assertIn("Thursdays", out)
        self.assertNotIn("half-written", out)
        self.assertIn("template v2", self.bridge.search_project("my-app", "invoice generator template"))

    def test_search_nothing(self):
        self.assertIn("Nothing about that", self.bridge.search_project("Bike shop", "quantum spaceship telescope"))

    def test_read_file_blocks_traversal(self):
        self.assertIn("every Friday", self.bridge.read_file("Garden blog", "notes.md"))
        for bad in ("../secret.txt", "../shop/_card.md", str(self.root / "secret.txt")):
            with self.assertRaises(ValueError):
                self.bridge.read_file("Garden blog", bad)

    def test_update_card_backs_up_and_respects_read_only(self):
        self.bridge.update_card("Bike shop", "# Bike shop\nNew prices.")
        self.assertIn("New prices", (self.root / "shop" / "_card.md").read_text(encoding="utf-8"))
        self.assertEqual(len(list((self.root / "data" / "card-history").glob("*.md"))), 1)
        with self.assertRaises(ValueError):
            self.bridge.update_card("Second brain", "overwrite")

    def test_mailbox_round_trip(self):
        msg = self.bridge.ask("Garden blog", "Bike shop", "What does the city bike cost?")
        thread = msg.split("thread ")[1].split(")")[0]
        self.assertIn("your turn", self.bridge.inbox("Bike shop"))
        self.assertIn("waiting for the other project", self.bridge.inbox("Garden blog"))

        files = list((self.root / "mailbox").glob("*.md"))
        self.assertEqual(len(files), 1)
        self.assertIn("__question__from-garden-blog__to-bike-shop.md", files[0].name)
        self.assertIn("02__answer__from-bike-shop__to-garden-blog.md", files[0].read_text(encoding="utf-8"))

        self.bridge.reply(thread, "Bike shop", "450 USD.")
        self.assertIn("your turn", self.bridge.inbox("Garden blog"))
        self.bridge.reply(thread, "Garden blog", "Thanks", close=True)
        self.assertIn("closed", self.bridge.inbox("Bike shop"))
        with self.assertRaises(ValueError):
            self.bridge.reply(thread, "Second brain", "intruding")

    def test_reads_legacy_spanish_messages(self):
        (self.root / "mailbox").mkdir()
        (self.root / "mailbox" / "old.md").write_text(
            "  ---\n  hilo: 1\n  n: 1\n  tipo: pregunta\n  de: Garden blog\n  para: Bike shop\n  ---\n\n¿Precio?\n\n"
            "<!-- guia-buzon -->\nguide", encoding="utf-8")
        out = self.bridge.inbox("Bike shop")
        self.assertIn("your turn", out)
        self.assertNotIn("guide", out)

    def test_parse_rejects_garbage(self):
        self.assertIsNone(pb.parse_message("no header here"))
        self.assertIsNone(pb.parse_message("---\nthread: a\nn: x\ntype: question\n---\nbody"))


if __name__ == "__main__":
    unittest.main()
