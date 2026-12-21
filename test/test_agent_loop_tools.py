import http.client
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from agent_loop import agent, papers, search
from agent_loop.roles import Role

ROOT = Path(__file__).resolve().parents[1]

ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><entry>
<title>ReAct: Synergizing Reasoning
  and Acting</title><summary> We show
it works. </summary></entry></feed>"""
EMPTY = '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
CROSSREF = json.dumps({"message": {"title": ["MapReduce"], "subtitle": ["simplified data processing"], "abstract": "<jats:p>Simple is fast.</jats:p>"}})


class TempFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class PapersTests(TempFolder):
    def setUp(self):
        super().setUp()
        waiting = mock.patch("time.sleep")
        self.waited = waiting.start()
        self.addCleanup(waiting.stop)

    def registry(self, *answers):
        """Each answer is given once, in order. The real registries are never asked."""
        opened = mock.patch("urllib.request.urlopen", side_effect=[a if isinstance(a, Exception) else io.BytesIO(a.encode()) for a in answers])
        self.addCleanup(opened.stop)
        return opened.start()

    def test_reads_arxiv_in_every_usual_spelling(self):
        for name in ("arXiv:2210.03629", "2210.03629v3", "https://arxiv.org/abs/2210.03629", "10.48550/arXiv.2210.03629"):
            asked = self.registry(ATOM)
            paper = papers.lookup(name)
            self.assertEqual((paper.id, paper.title, paper.abstract), ("arXiv:2210.03629", "ReAct: Synergizing Reasoning and Acting", "We show it works."))
            self.assertIn("id_list=2210.03629", asked.call_args.args[0].full_url)

    def test_reads_a_doi(self):
        asked = self.registry(CROSSREF)
        paper = papers.lookup("https://doi.org/10.1145/1327452.1327492")
        self.assertEqual((paper.id, paper.title, paper.abstract), ("doi:10.1145/1327452.1327492", "MapReduce: simplified data processing", "Simple is fast."))
        self.assertIn("api.crossref.org", asked.call_args.args[0].full_url)

    def test_unknown_paper_is_none(self):
        self.registry(EMPTY)
        self.assertIsNone(papers.lookup("arXiv:9999.99999"))
        self.registry(urllib.error.HTTPError("", 404, "Not Found", {}, None))
        self.assertIsNone(papers.lookup("10.1145/1.2"))
        self.assertIsNone(papers.lookup("some blog post"))

    def test_registry_trouble_is_not_the_same_as_unknown(self):
        for trouble, words in (
            (urllib.error.URLError("no network"), "export.arxiv.org did not answer: no network"),
            (urllib.error.HTTPError("", 503, "Busy", {}, None), "HTTP Error 503: Busy"),
            (http.client.IncompleteRead(b""), "did not answer"),
        ):
            self.registry(trouble, trouble)
            with self.assertRaisesRegex(papers.Unreachable, words):
                papers.lookup("arXiv:2210.03629")
        self.registry("<html>Welcome to the hotel wifi<br></html>")
        with self.assertRaisesRegex(papers.Unreachable, "can't be read"):
            papers.lookup("arXiv:2210.03629")

    def test_a_short_hiccup_is_tried_again_and_every_request_waits_first(self):
        asked = self.registry(urllib.error.HTTPError("", 429, "Slow down", {}, None), ATOM)
        self.assertEqual(papers.lookup("arXiv:2210.03629").id, "arXiv:2210.03629")
        self.assertEqual((asked.call_count, self.waited.call_count), (2, 2))
        self.assertGreaterEqual(min(call.args[0] for call in self.waited.call_args_list), 3)

    def test_a_quote_has_to_be_in_the_abstract(self):
        paper = papers.Paper("x", "", "Tests that share state fail at random.  We measured\n59% of them.", "")
        self.assertTrue(papers.quotes(paper, "We measured 59% of them."))
        self.assertFalse(papers.quotes(paper, "We measured 95% of them."))
        self.assertFalse(papers.quotes(paper, "share state"))
        self.assertFalse(papers.quotes(paper, ""))

    def test_titles_match_by_words_not_by_punctuation(self):
        self.assertTrue(papers.same_title("On micro-kernel construction", "On Micro-Kernel Construction."))
        self.assertTrue(papers.same_title("On micro-kernel construction", "On Micro-Kernel Construction: Ten Years Later"))
        self.assertFalse(papers.same_title("On micro-kernel construction", "On the design of plugin systems"))


class SearchTests(TempFolder):
    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.write("docs/retry.md", "# Retry policy\n\nAdapters retry a failed call three times.\n")
        self.write("docs/other.md", "# Colours\n\nThe button is blue.\n")
        self.write("engine.py", "class OrderQueue:\n    pass\n")

    def best(self, query):
        found = search.search(self.root, query)
        return found[0].path if found else None

    def test_finds_the_file_that_answers(self):
        self.assertEqual(self.best("how often does an adapter retry"), "docs/retry.md")
        self.assertEqual(self.best("order queue"), "engine.py")
        self.assertIsNone(self.best("what is it"))

    def test_covers_lessons_but_not_the_other_loop_files(self):
        self.write(".loop/lessons.md", "- zebra crossing\n")
        self.write(".loop/journal.jsonl", "giraffe\n")
        self.assertEqual(self.best("zebra"), ".loop/lessons.md")
        self.assertIsNone(self.best("giraffe"))

    def test_leaves_out_ignored_and_binary_files(self):
        self.write(".gitignore", "secret.txt\n")
        self.write("secret.txt", "walrus")
        (self.root / "image.bin").write_bytes(b"walrus \xff\xfe")
        self.assertIsNone(self.best("walrus"))

    def test_points_to_the_line_of_a_section_in_a_long_file(self):
        self.write("long.md", "# One\n" + "filler\n" * 30 + "# Two\nplatypus\n")
        self.assertEqual(search.search(self.root, "platypus")[0].line, 32)


class AgentCallTests(TempFolder):
    """A small script stands in for the `claude` command."""

    def call(self, reply, role=Role("builder", "", "haiku", ("Read", "Edit", "Bash"), "Be good."), minutes=1, script=None):
        program = self.write("bin/claude", script or (
            f"#!{sys.executable}\nimport json, os, sys\n"
            f"json.dump({{'args': sys.argv[1:], 'prompt': sys.stdin.read(), 'inside': os.environ.get('{agent.INSIDE}')}}, open('seen.json', 'w'))\n"
            f"print({json.dumps(reply)!r})\n"
        ))
        program.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.root / 'bin'}:{os.environ['PATH']}"}):
            return agent.call(self.root, role, "Do it.", {"type": "object"}, model="haiku", usd=1.5, minutes=minutes, commands=["make test"])

    def test_passes_the_role_and_returns_the_answer_with_its_cost(self):
        reply = self.call({"subtype": "success", "structured_output": {"a": 1}, "total_cost_usd": 0.2, "session_id": "s"})
        self.assertEqual((reply.data, reply.usd, reply.session, reply.error), ({"a": 1}, 0.2, "s", ""))
        seen = json.loads((self.root / "seen.json").read_text())
        args = seen["args"]
        self.assertEqual((seen["prompt"], seen["inside"]), ("Do it.", "1"))
        self.assertEqual(args[args.index("--model") + 1], "haiku")
        self.assertEqual(args[args.index("--tools") + 1], "Read,Edit,Bash")
        self.assertEqual(args[args.index("--max-budget-usd") + 1], "1.50")
        self.assertEqual(args[args.index("--permission-mode") + 1], "acceptEdits")
        self.assertEqual(args[args.index("--disallowedTools") + 1], "Edit(.loop/**)")
        self.assertEqual(args[args.index("--allowedTools") + 1:], [
            "Bash(python3 -m agent_loop search *)", "Bash(python3 -m agent_loop check)", "Bash(make test)",
        ])

    def test_a_reading_role_can_not_edit(self):
        self.call({"structured_output": {}}, role=Role("validator", "", "opus", ("Read", "Bash"), ""))
        args = json.loads((self.root / "seen.json").read_text())["args"]
        self.assertEqual(args[args.index("--permission-mode") + 1], "manual")

    def test_a_used_up_budget_is_a_failed_call(self):
        reply = self.call({"subtype": "error_max_budget_usd", "is_error": True, "errors": ["Reached maximum budget"], "total_cost_usd": 1.6})
        self.assertEqual((reply.error, reply.usd), ("Reached maximum budget", 1.6))

    def test_a_missing_answer_is_a_failed_call(self):
        self.assertTrue(self.call({"subtype": "success", "result": "hello"}).error)

    def test_a_call_that_hangs_is_stopped_and_counted_in_full(self):
        reply = self.call({}, minutes=0.01, script="#!/bin/sh\nsleep 30\n")
        self.assertIn("stopped after", reply.error)
        self.assertEqual(reply.usd, 1.5)

    def test_claude_that_can_not_work_at_all_raises(self):
        with self.assertRaisesRegex(agent.AgentDown, "Please run /login"):
            self.call({"subtype": "success", "is_error": True, "result": "Please run /login"})
        with self.assertRaisesRegex(agent.AgentDown, "boom"):
            self.call({}, script="#!/bin/sh\necho boom >&2\nexit 1\n")
        with mock.patch.dict(os.environ, {"PATH": ""}), self.assertRaisesRegex(agent.AgentDown, "not installed"):
            agent.call(self.root, Role("a", "", "haiku", (), ""), "", {}, model="haiku", usd=1, minutes=1, commands=[])


class CommandLineTests(TempFolder):
    def setUp(self):
        super().setUp()
        shutil.copytree(ROOT / "agent_loop", self.root / "agent_loop", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(ROOT / "loop.json", self.root)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        blocked = {"id": "M1.1", "title": "Pick a way", "status": "blocked", "why": "architecture", "question": "Which way?"}
        self.write(".loop/state.json", json.dumps({"spent_usd": 1, "tasks": [{"id": "M1", "title": "M1-x", "status": "waiting"}, blocked]}))

    def loop(self, *args, inside=False):
        env = {key: value for key, value in os.environ.items() if key != agent.INSIDE} | ({agent.INSIDE: "1"} if inside else {})
        done = subprocess.run([sys.executable, "-m", "agent_loop", *args], cwd=self.root, env=env, capture_output=True, text=True)
        return done.returncode, done.stdout

    def messages(self):
        return [json.loads(path.read_text()) for path in sorted((self.root / ".loop/inbox").glob("*.json"))]

    def test_status_shows_what_needs_a_person(self):
        code, out = self.loop("status")
        self.assertEqual(code, 0)
        self.assertIn("Which way?", out)
        self.assertIn("answer M1.1", out)

    def test_answer_waits_in_the_inbox(self):
        self.assertEqual(self.loop("answer", "M1.1", "Left.")[0], 0)
        self.assertEqual(self.messages(), [{"do": "answer", "task": "M1.1", "text": "Left."}])

    def test_answer_to_a_task_that_did_not_ask_is_refused(self):
        self.assertEqual(self.loop("answer", "M1", "Left.")[0], 1)
        self.assertEqual(self.loop("retry", "M1")[0], 1)
        self.assertEqual(self.loop("drop", "M9")[0], 1)
        self.assertEqual(self.messages(), [])

    def test_an_agent_can_search_but_not_speak_for_a_person(self):
        self.assertEqual(self.loop("search", "agent", inside=True)[0], 0)
        for command in (("answer", "M1.1", "Left."), ("retry", "M1.1"), ("drop", "M1.1"), ("add", "more"), ("run",)):
            code, out = self.loop(*command, inside=True)
            self.assertEqual(code, 1)
            self.assertIn("Only a person", out)
        self.assertEqual(self.messages(), [])


if __name__ == "__main__":
    unittest.main()
