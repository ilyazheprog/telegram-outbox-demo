import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from demo import SCENARIOS, run
from outbox import confirm, database, send_next


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.sqlite"
        with database(self.path) as db:
            db.execute("INSERT INTO drafts VALUES (1, 1)")

    def test_replay_and_second_click_are_different(self):
        steps = run("double")["steps"]
        self.assertEqual(
            [s["status"] for s in steps],
            ["created", "duplicate_event", "already_confirmed", "sent"],
        )
        self.assertEqual([s["orders"] for s in steps], [1, 1, 1, 1])
        self.assertEqual(steps[-1]["received"], [1])

    def test_expired_button_and_fresh_confirmation(self):
        steps = run("edit")["steps"]
        self.assertEqual(steps[1]["status"], "stale_draft")
        self.assertEqual([s["orders"] for s in steps], [0, 0, 1, 1])
        self.assertEqual([s["pending"] for s in steps], [0, 0, 1, 0])
        self.assertEqual(steps[-1]["received"], [1])

    def test_restart_before_send(self):
        steps = run("restart")["steps"]
        self.assertEqual([s["pending"] for s in steps], [1, 1, 0, 0])
        self.assertEqual([s["received"] for s in steps], [[], [], [1], [1]])
        self.assertEqual(steps[-1]["status"], "idle")

    def test_ack_lost_after_recipient_accepted(self):
        steps = run("lost")["steps"]
        self.assertEqual([s["orders"] for s in steps], [1] * 5)
        self.assertEqual([s["pending"] for s in steps], [1, 1, 1, 0, 0])
        self.assertEqual([s["received"] for s in steps], [[], [1], [1], [1, 1], [1, 1]])

    def test_language_only_changes_descriptions(self):
        for name in SCENARIOS:
            with self.subTest(scenario=name):
                ru, en = run(name), run(name, "en")
                self.assertEqual(ru["id"], en["id"])
                self.assertTrue(en["title"].isascii())
                self.assertNotEqual(ru["title"], en["title"])
                for original, translated in zip(ru["steps"], en["steps"], strict=True):
                    for key in ("label", "detail"):
                        text = translated.pop(key)
                        self.assertTrue(text and text.isascii())
                        self.assertNotEqual(original.pop(key), text)
                    self.assertEqual(original, translated)

    def test_failure_before_acceptance(self):
        def offline(_):
            raise ConnectionError("offline")

        received: list[int] = []
        with database(self.path) as db:
            confirm(db, 11, 1, 1)
            with self.assertRaises(ConnectionError):
                send_next(db, offline)
            self.assertEqual(send_next(db, received.append), "sent")
            self.assertEqual(send_next(db, received.append), "idle")
        self.assertEqual(received, [1])

    def test_outbox_error_rolls_back_order_and_event(self):
        with database(self.path) as db:
            db.execute("""
                CREATE TEMP TRIGGER fail_write BEFORE INSERT ON outbox
                BEGIN SELECT RAISE(ABORT, 'outbox unavailable'); END;
            """)
            with self.assertRaisesRegex(sqlite3.IntegrityError, "outbox unavailable"):
                confirm(db, 11, 1, 1)
            self.assertEqual(db.execute("SELECT id FROM orders").fetchall(), [])
            self.assertEqual(db.execute("SELECT update_id FROM events").fetchall(), [])
            db.execute("DROP TRIGGER fail_write")
            self.assertEqual(confirm(db, 11, 1, 1), "created")

    def test_two_connections_confirm_the_same_draft(self):
        ready = Barrier(2, timeout=5)

        def click(event):
            with database(self.path) as db:
                ready.wait()
                return confirm(db, event, 1, 1)

        with ThreadPoolExecutor(max_workers=2) as workers:
            statuses = list(workers.map(click, (11, 12)))
        self.assertCountEqual(statuses, ["created", "already_confirmed"])
        with database(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 1)

    def test_separate_drafts_produce_separate_orders(self):
        received: list[int] = []
        with database(self.path) as db:
            db.execute("INSERT INTO drafts VALUES (2, 1)")
            self.assertEqual(confirm(db, 11, 1, 1), "created")
            self.assertEqual(confirm(db, 12, 2, 1), "created")
            send_next(db, received.append)
            send_next(db, received.append)
        self.assertEqual(received, [1, 2])


if __name__ == "__main__":
    unittest.main()
