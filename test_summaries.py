"""AI summary tests; no model is ever called."""
import json
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import dashboard
import inbox
import summaries
import test_dashboard

SID = test_dashboard.SID
REPLY = {"title": "Fixture build", "summary": "The fixture is built.", "action": "Review it."}


class SummaryTests(unittest.TestCase):
    setUp = test_dashboard.DashboardTests.setUp
    write_events = test_dashboard.DashboardTests.write_events
    codex_rows = test_dashboard.DashboardTests.codex_rows

    def todo(self):
        self.write_events(self.log, self.codex_rows())
        dashboard.snapshot()
        dashboard.action("read", {"id": SID, "read": False})
        return dashboard.snapshot()["chats"]

    def codex_db(self, name):
        with sqlite3.connect(self.root / ".codex/state_5.sqlite") as db:
            db.execute("CREATE TABLE threads (id TEXT, name TEXT, title TEXT, cwd TEXT, archived INTEGER)")
            db.execute("INSERT INTO threads VALUES (?, ?, 'raw first message', 'C:/p', 0)", (SID, name))
        db.close()

    def test_codex_name_beats_raw_first_message(self):
        self.write_events(self.log, self.codex_rows())
        self.codex_db("Proper name")
        row = dashboard.snapshot()["chats"][0]
        self.assertEqual((row["title"], row["details"]["named"]), ("Proper name", True))

    def test_unnamed_codex_chat_uses_cleaned_message(self):
        self.write_events(self.log, self.codex_rows())
        self.codex_db(None)
        row = dashboard.snapshot()["chats"][0]
        self.assertEqual((row["title"], row["details"]["named"]), ("Build the fixture project", False))

    def test_links_are_removed_from_titles(self):
        url = "https://www.example.org/a/Rules.pdf"
        self.assertEqual(inbox.clean_title(f"[{url}]({url})\u00a0walk me through it"), "walk me through it")
        self.assertEqual(inbox.clean_title("read [the plan](C:/x.md) first"), "read the plan first")
        self.assertEqual(inbox.clean_title(url), "example.org/a/Rules.pdf")
        self.assertEqual(inbox.clean_title(f"[{url}]({url})"), "example.org/a/Rules.pdf")

    def test_summary_once_per_answer_and_title_for_unnamed_chat(self):
        rows = self.todo()
        calls = []
        def call(*args):
            calls.append(args)
            return dict(REPLY)
        self.assertEqual(summaries.run_once(rows, "terra", call), 1)
        self.assertEqual(calls, [("terra", "Build the fixture project", "Fixture complete")])
        row = dashboard.snapshot()["chats"][0]
        self.assertEqual(row["title"], "Fixture build")
        self.assertEqual(row["ai"], {"summary": "The fixture is built.", "action": "Review it."})
        self.assertEqual(summaries.run_once([row], "terra", call), 0)
        self.assertFalse(row["read"])
        self.write_events(self.log, self.codex_rows() + [{"type": "event_msg", "payload": {
            "type": "task_complete", "last_agent_message": "A newer answer"}}])
        row = dashboard.snapshot()["chats"][0]
        self.assertIsNone(row["ai"])
        self.assertEqual(len(summaries.wanted([row], summaries.load())), 1)

    def test_only_todo_chats_are_sent(self):
        row = self.todo()[0]
        for change in ({"read": True}, {"archived": True}, {"automated": True}, {"managed_by_t3": True},
                       {"state": "working"}, {"last": ""}, {"snoozed_until": 9e12}):
            self.assertEqual(summaries.wanted([{**row, **change}], {}), [], change)
        self.assertEqual(len(summaries.wanted([row], {})), 1)

    def test_app_name_kept_and_off_hides_results(self):
        self.write_events(self.log, self.codex_rows())
        self.codex_db("Proper name")
        row = dashboard.snapshot()["chats"][0]
        summaries.save({SID: {**REPLY, "key": summaries.key_of(row["last"]), "at": 1}})
        row = dashboard.snapshot()["chats"][0]
        self.assertEqual((row["title"], row["ai"]["action"]), ("Proper name", "Review it."))
        dashboard.action("settings", {"summary_model": "off"})
        self.assertIsNone(dashboard.snapshot()["chats"][0]["ai"])
        with self.assertRaises(ValueError):
            dashboard.action("settings", {"summary_model": "other"})

    def test_failure_is_raised_and_saves_nothing(self):
        rows = self.todo()
        def fail(*_):
            raise RuntimeError("signed out")
        with patch.object(inbox, "log"), self.assertRaises(RuntimeError):
            summaries.run_once(rows, "haiku", fail)
        self.assertEqual(summaries.load(), {})

    def test_haiku_reply_and_sign_in_error(self):
        good = SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"result": "```json\n" + json.dumps(REPLY) + "\n```"}))
        bad = SimpleNamespace(returncode=1, stderr="", stdout=json.dumps({"is_error": True, "result": "Failed to authenticate"}))
        with patch.object(summaries, "_find", return_value="claude"):
            with patch.object(summaries, "_run", return_value=good):
                self.assertEqual(summaries.ask("haiku", "t", "x"), REPLY)
            with patch.object(summaries, "_run", return_value=bad), self.assertRaisesRegex(RuntimeError, "authenticate"):
                summaries.ask("haiku", "t", "x")

    def test_scratch_folders_share_a_readable_label(self):
        rows = self.codex_rows()
        rows[0]["payload"]["cwd"] = "\\\\?\\C:\\Users\\x\\Documents\\Codex\\2026-12-22\\https-www-example"
        self.write_events(self.log, rows)
        row = dashboard.snapshot()["chats"][0]
        self.assertEqual((row["project"], row["project_key"]), ("Codex chat", "__scratch_codex__"))
