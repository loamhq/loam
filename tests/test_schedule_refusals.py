#!/usr/bin/env python3
"""Synchronous schedule errors and refusal history, without a live manager or provider."""

import json
import subprocess
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import loam_attention as attention  # noqa: E402
import loam_cron  # noqa: E402
import loam_schedule as schedules  # noqa: E402


def cli(*args, text=None):
    return subprocess.run([sys.executable, str(ROOT / "bin" / "schedule"), *args],
                          input=text, capture_output=True, text=True, check=False)


class ScheduleRefusals(unittest.TestCase):
    def test_agent_sees_each_refusal_in_the_command_result(self):
        agent = "timer-caller"
        folder = loam_cron.AI_LABS / agent / "crons"
        folder.mkdir(parents=True)
        (folder.parent / "agent.json").write_text("{}")
        at = (schedules.now_utc() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M UTC")
        record = f"---\nat: {at}\nenabled: true\nnote: a promise\n---\n\nKeep the promise.\n"
        for index in range(5):
            (folder / f"pending-{index}.md").write_text(record)

        for name, lane, reason, expected in (
            ("bad-lane", "chat", "a promise", f"'chat' is not a lane ({', '.join(schedules.LANES)})"),
            ("no-reason", "wake", None, "has none. Say why the schedule is changing."),
            ("over-cap", "cron", "a promise", "the cap is 5"),
        ):
            with self.subTest(name=name):
                flags = ["--reason", reason] if reason else []
                done = cli("set", agent, name, "-", "--actor", agent, "--lane", lane,
                           *flags, text=record)
                self.assertEqual(done.returncode, 1, done.stderr)
                self.assertIn(expected, done.stderr)
                self.assertFalse((folder / f"{name}.md").exists())
                print(done.stderr.strip())

    def test_list_keeps_refusal_until_replaced(self):
        new = "---\nenabled: true\n---\n\nDo the work.\n"

        def event(kind, agent, name, day, **fields):
            schedules.log({"kind": kind, "agent": agent, "record": name,
                           "ts": f"2020-01-{day:02}T12:00:00Z", **fields})

        event("change", "a", "retry", 20, op="create", after=new)
        event("refused", "a", "retry", 21, why="first")
        event("refused", "a", "retry", 22, why="latest")
        event("change", "a", "retry", 23, op="done", after=new)
        event("change", "a", "retry", 24, op="delete", after=None)
        event("refused", "b", "retry", 21, why="separate agent")
        event("change", "b", "retry", 26, op="create", after=new)
        event("refused", "c", "older", 20, why="outside the date range")
        event("refused", "d", "last-day", 25, why="inclusive")

        filters = ("--since", "2020-01-21", "--until", "2020-01-25")
        done = cli("refused", *filters)
        self.assertEqual(done.returncode, 0, done.stderr)
        rows = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([(row["agent"], row["count"]) for row in rows], [("a", 1), ("d", 1)])
        self.assertEqual(rows[0]["records"][0]["why"], "latest")
        self.assertNotIn(new, done.stdout)
        counts = cli("refused", *filters, "--agent", "b", "--counts")
        self.assertEqual(json.loads(counts.stdout), {"agent": "b", "count": 0})

    def test_direct_refusal_queues_one_wake(self):
        agent = "file-writer"
        folder = loam_cron.AI_LABS / agent / "crons"
        folder.mkdir(parents=True)
        (folder.parent / "agent.json").write_text("{}")
        record = folder / "reminder.md"
        text = "---\nschedule: daily at 04:00 PT\n---\nKeep the promise.\n"
        record.write_text(text)
        systemd = schedules.Systemd(unit_dir=folder.parent / "units")

        # Legacy refusals and synchronous refusals have no wake to send.
        schedules.log({"kind": "refused", "agent": agent, "record": "old", "direct": True,
                       "why": "old refusal"})
        with (patch("loam_claim_start.unclaimed", return_value=False),
              patch("loam_claim_start.claimed_at", return_value=""),
              patch.object(attention, "awake", return_value=[agent]),
              patch("loam_results.kick") as kick):
            with patch.object(attention, "tell", return_value="failed: temporary error"):
                schedules.reconcile([agent], systemd=systemd, notify=True)
            self.assertFalse(attention.pending(agent))
            schedules.reconcile([agent], systemd=systemd, notify=True)
            schedules.reconcile([agent], systemd=systemd, notify=True)

            kick.assert_called_once_with(agent)
            facts = attention.pending(agent)
            self.assertEqual(len(facts), 1)
            prompt = attention.input_text(facts)
            self.assertIn("Loam refused a change to your crons/reminder.md", prompt)
            self.assertIn("Say why the schedule is changing", prompt)
            self.assertEqual(record.read_text(), text)
            self.assertIsNone(schedules.read_text(schedules.applied_path(agent, "reminder")))
            refusals = [e for e in schedules.events() if e.get("notify") and e["agent"] == agent]
            self.assertEqual(len(refusals), 1)
            self.assertEqual(facts[0]["to"], agent)
            self.assertIn(refusals[0]["id"], facts[0]["key"])
            # No leak to the system's usual recipient while this agent is archived.
            with (patch.object(attention, "awake", return_value=["another-agent"]),
                  patch.object(attention, "persona", return_value="another-agent")):
                self.assertFalse(attention.pending("another-agent"))
                self.assertFalse(attention.recipients(facts))


if __name__ == "__main__":
    unittest.main()
