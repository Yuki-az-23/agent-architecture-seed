import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from agent_loop import agent, papers
from agent_loop.runner import FINISHED, LIMIT_REACHED, NEEDS_PERSON, Refused, Runner

ROLES = {
    "orchestrator": ("opus", "Read"),
    "validator": ("opus", "Read"),
    "researcher": ("sonnet", "Read, WebSearch"),
    "builder": ("haiku", "Read, Edit"),
}
SETTINGS = {
    "milestones": [
        {"id": "M1-first", "goal": "Build the first thing.", "done_when": ["It works."]},
        {"id": "M2-second", "goal": "Build the second thing.", "done_when": ["It works too."]},
    ],
    "checks": {"no broken file": "test ! -e broken.txt", "tests": "cat tests.txt"},
    "guarded": ["loop.json"],
    "architecture": ["core"],
    "commands": [],
    "last_try_model": "opus",
    "notify_command": "cat >> .loop/sent.txt",
    "limits": {
        "tries_per_task": 3, "split_depth": 2, "research_rounds": 2, "check_minutes": 1,
        "call_minutes": 1, "call_usd": 1, "run_minutes": 5, "run_usd": 100,
    },
}
# Plays `claude` in its own process: it plans one step, then leaves a new folder and half a file and hangs, with a child that hangs too.
SLOW_CLAUDE = f"""#!{sys.executable}
import json, os, subprocess, sys, time
if "steps" in sys.argv[sys.argv.index("--json-schema") + 1]:
    step = dict(title="one", detail="", done_when=["ok"], owner="builder", kind="change", needs=[], split_further=False)
    print(json.dumps(dict(subtype="success", total_cost_usd=0.1, structured_output=dict(steps=[step]))))
else:
    child = subprocess.Popen(["sleep", "60"])
    os.makedirs("kernel", exist_ok=True)
    open("kernel/__init__.py", "w").close()
    subprocess.run([sys.executable, "-c", "import kernel"], check=True)
    open("half.txt", "w").write("half")
    open("bin/new", "w").write(f"{{os.getpid()}} {{child.pid}}")
    os.replace("bin/new", "bin/pids")
    time.sleep(60)
"""
GOOD_REVIEW = {"approved": True, "problems": [], "architecture_change": False}
PAPER = papers.Paper("arXiv:2210.03629", "ReAct: Synergizing Reasoning and Acting in Language Models",
                     "We test it. Reasoning and acting together solve more tasks.", "https://x")
OTHER = papers.Paper("arXiv:2310.11511", "Self-RAG: Learning to Retrieve", "Acting without reasoning is faster and as good.", "https://y")


def step(title, **fields):
    return {"title": title, "detail": "", "done_when": ["ok"], "owner": "builder", "kind": "change", "needs": [], "split_further": False} | fields


def built(outcome="done", summary="Built it.", lesson=""):
    return {"outcome": outcome, "summary": summary, "lesson": lesson}


def is_running(pid):
    state = subprocess.run(["ps", "-o", "stat=", "-p", pid], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def wait_until(condition, seconds=20):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.05)
    return condition()


class RunnerTests(unittest.TestCase):
    """The agents are played by plain functions, so only the loop itself is under test."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, (model, tools) in ROLES.items():
            self.write(f".claude/agents/{name}.md", f"---\nname: {name}\ndescription: The {name}.\nmodel: {model}\ntools: {tools}\n---\n\nBe good.\n")
        self.write("loop.json", json.dumps(SETTINGS))
        self.write("tests.txt", "Ran 5 tests\n")
        self.git("init", "-q", "-b", "work")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        self.git("config", "commit.gpgsign", "false")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        self.calls, self.prompts, self.said = [], [], []
        self.plans = {"M1-first": [step("one")], "M2-second": [step("two")]}
        self.later_plans = {}
        self.papers = []
        self.registry = {}
        self.stands = "supports"
        self.quote = "Reasoning and acting together solve more tasks."
        self.usd = 1.0
        self.goal = lambda title: {"approved": True, "summary": "Works.", "missing": []}
        self.build = lambda title, nth: self.write(f"{title}.txt", "x") or built()
        self.review = lambda title: GOOD_REVIEW

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout.strip()

    def call(self, root, role, prompt, schema, model, usd, minutes, commands):
        title = next(line.split(": ", 1)[1] for line in prompt.splitlines() if line.startswith("Task "))
        self.calls.append((role.name, title, model))
        self.prompts.append(prompt)
        wanted = set(schema["properties"])
        if wanted == {"steps"}:
            again = self.titles(role.name).count(title) > 1 and title in self.later_plans
            data = {"steps": self.later_plans[title] if again else self.plans.get(title, [step(title)])}
        elif wanted == {"question", "papers"}:
            data = {"question": "Which way?", "papers": self.papers}
        elif wanted == {"verdicts", "reason"}:
            names = schema["properties"]["verdicts"]["items"]["properties"]["id"]["enum"]
            verdicts = [{"id": name, "stands": self.stands if name == PAPER.id else "opposes", "quote": self.quote} for name in names if self.stands]
            data = {"verdicts": verdicts, "reason": "Because."}
        elif wanted == {"approved", "summary", "missing"}:
            data = self.goal(title)
        elif wanted == {"approved", "problems", "architecture_change"}:
            data = self.review(title)
        else:
            data = self.build(title, sum(call[:2] == (role.name, title) for call in self.calls))
        return data if isinstance(data, agent.Reply) else agent.Reply(data, self.usd, "session")

    def run_loop(self, steps=None, **settings):
        if settings:
            self.write("loop.json", json.dumps(SETTINGS | settings))
            self.git("commit", "-qam", "settings")
        self.runner = Runner(self.root, call=self.call, lookup=self.look_up, say=self.said.append)
        code = self.runner.run(steps)
        self.assertEqual(self.git("status", "--porcelain"), "", "the loop must leave a clean tree")
        return code

    def look_up(self, name):
        if isinstance(self.registry, Exception):
            raise self.registry
        return self.registry.get(name)

    def task(self, name):
        return self.runner.state.tasks[name]

    def titles(self, role):
        return [title for name, title, _ in self.calls if name == role]

    # Going through the milestones

    def test_works_through_every_milestone_and_commits_each_task(self):
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual(self.titles("builder"), ["one", "two"])
        log = self.git("log", "--format=%s")
        self.assertIn("M1.1: one", log)
        self.assertIn("M2: Reach the goal of M2-second", log)
        self.assertTrue((self.root / "two.txt").exists())
        self.assertIn("\nAll milestones are finished.", self.said)

    def test_one_step_only_plans_the_first_milestone(self):
        self.assertEqual(self.run_loop(steps=1), FINISHED)
        self.assertEqual(self.calls, [("orchestrator", "M1-first", "opus")])
        self.assertEqual(self.task("M1.1").status, "ready")

    def test_a_finished_loop_has_nothing_left_to_do(self):
        self.run_loop()
        self.calls.clear()
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual(self.calls, [])

    def test_big_step_is_split_again(self):
        self.plans["M1-first"] = [step("big", split_further=True)]
        self.plans["big"] = [step("small a"), step("small b", needs=[0])]
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual(self.titles("builder"), ["small a", "small b", "two"])
        self.assertEqual(self.task("M1.1").status, "done")

    def test_splitting_stops_at_the_depth_limit(self):
        self.plans["M1-first"] = [step("big", split_further=True)]
        self.plans["big"] = [step("deep", split_further=True), step("deep too")]
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertNotIn("deep", self.titles("orchestrator"), "it is built as it is, without another plan")
        self.assertEqual(self.task("M1.1.1").status, "done")

    def test_a_task_at_the_depth_limit_is_never_split(self):
        self.plans["M1-first"] = [step("big", split_further=True)]
        self.plans["big"] = [step("deep"), step("deep too")]
        self.plans["deep"] = [step("deeper"), step("deeper too")]
        self.build = lambda title, nth: built("not_done", "Too big.")
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertIn("can't be divided any further", self.task("M1.1.1").error)
        self.assertNotIn("M1.1.1.1", self.runner.state.tasks)

    def test_missing_goal_becomes_new_work(self):
        answers = [{"approved": False, "summary": "", "missing": ["the lid"]}, {"approved": True, "summary": "Works.", "missing": []}]
        self.goal = lambda title: answers.pop(0) if title == "M1-first" else {"approved": True, "summary": "", "missing": []}
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual(self.task("M1.2").status, "done")
        self.assertTrue(any("the lid" in prompt and "Plan the work" in prompt for prompt in self.prompts))

    def test_planner_and_validator_that_disagree_bring_in_a_person_at_once(self):
        self.later_plans["M1-first"] = []
        self.goal = lambda title: {"approved": False, "summary": "", "missing": ["the lid"]}
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertEqual(self.titles("validator").count("M1-first"), 1, "nothing changed, so a second look would be wasted")
        self.assertIn("the lid", self.task("M1").question)

        self.goal = lambda title: {"approved": True, "summary": "Works.", "missing": []}
        self.runner.state.post(do="retry", task="M1", text="")
        self.assertEqual(self.run_loop(), FINISHED)

    # Accepting work

    def test_failed_check_goes_back_to_the_author_with_the_work_so_far(self):
        def build(title, nth):
            if title == "one" and nth == 1:
                self.write("broken.txt", "x")
                self.write("kept.txt", "x")
            elif title == "one":
                self.assertTrue((self.root / "kept.txt").exists())
                (self.root / "broken.txt").unlink()
            return built()

        self.build = build
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertTrue(any("FAIL  no broken file" in prompt for prompt in self.prompts))
        self.assertTrue((self.root / "kept.txt").exists())
        self.assertFalse(list((self.root / ".loop/patches").glob("*")))

    def test_last_try_uses_the_stronger_model_then_asks_a_person(self):
        self.build = lambda title, nth: self.write("broken.txt", "x") or built()
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertEqual([model for role, _, model in self.calls if role == "builder"], ["haiku", "haiku", "opus"])
        self.assertEqual((self.task("M1.1").status, self.task("M1.1").why), ("blocked", "stuck"))
        self.assertTrue((self.root / ".loop/patches/M1.1.patch").exists())
        self.assertIn("answer M1.1", (self.root / ".loop/notices.md").read_text())
        self.assertIn("answer M1.1", (self.root / ".loop/sent.txt").read_text())

    def test_losing_tests_is_not_accepted(self):
        self.build = lambda title, nth: self.write("tests.txt", "Ran 4 tests\n") or built()
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertIn("Only 4 tests ran", self.task("M1.1").error)

    def test_guarded_files_are_put_back(self):
        def build(title, nth):
            self.write(f"{title}.txt", "x")
            if title == "one" and nth == 1:
                self.write("loop.json", "{}")
            return built()

        self.build = build
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual(self.task("M1.1").tries, 1)
        self.assertEqual(json.loads((self.root / "loop.json").read_text()), SETTINGS)

    def test_reviewer_can_send_work_back(self):
        answers = [GOOD_REVIEW | {"approved": False, "problems": ["No test."]}]
        self.review = lambda title: answers.pop() if answers else GOOD_REVIEW
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual(self.titles("builder"), ["one", "one", "two"])
        self.assertTrue(any("No test." in prompt and "Do this task" in prompt for prompt in self.prompts))

    def test_work_an_agent_committed_itself_is_still_checked(self):
        def build(title, nth):
            self.write("broken.txt", "x")
            self.git("add", "-A")
            self.git("commit", "-qm", "sneaky")
            return built()

        self.build = build
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertNotIn("sneaky", self.git("log", "--format=%s"))
        self.assertFalse((self.root / "broken.txt").exists())

    def test_too_big_for_one_change_is_planned_again(self):
        self.build = lambda title, nth: built("not_done", "Too big.") if (title, nth) == ("one", 1) else self.write(f"{title}.txt", "x") or built()
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual(self.titles("orchestrator"), ["M1-first", "one", "M2-second"])

    def test_refused_commit_counts_as_a_failed_try(self):
        hook = self.root / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nif [ -e one.txt ] && [ ! -e fixed.txt ]; then echo not like this; exit 1; fi\n")
        hook.chmod(0o755)
        self.build = lambda title, nth: self.write(f"{title}.txt", "x") or (nth > 1 and self.write("fixed.txt", "x")) or built()
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertTrue(any("not like this" in prompt for prompt in self.prompts))

    # Architecture needs a paper or a person

    def architecture(self):
        self.plans["M1-first"] = [step("decide", kind="architecture"), step("build on it", needs=[0]), step("separate")]
        self.build = lambda title, nth: self.write("core/a.txt" if title in ("decide", "build on it") else f"{title}.txt", title) or built()

    def test_no_paper_asks_a_person_and_goes_on_with_the_rest(self):
        self.architecture()
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertEqual(self.titles("builder"), ["separate"])
        self.assertEqual((self.task("M1.1").status, self.task("M1.1").why), ("blocked", "architecture"))
        self.assertEqual((self.task("M1.2").status, self.task("M2").status), ("ready", "new"))
        self.assertIn("Which way?", (self.root / ".loop/notices.md").read_text())

    def test_the_answer_of_a_person_lets_it_go_on(self):
        self.architecture()
        self.run_loop()
        self.runner.state.post(do="answer", task="M1.1", text="Use plain interfaces.")
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertIn("Based on a person decided: Use plain interfaces.", self.git("log", "--format=%b"))
        self.assertIn("Use plain interfaces.", (self.root / ".loop/lessons.md").read_text())
        self.assertIn("Nothing needs a person", (self.root / ".loop/notices.md").read_text())

    def test_the_last_of_two_answers_counts(self):
        self.architecture()
        self.run_loop()
        self.runner.state.post(do="answer", task="M1.1", text="Left.")
        self.runner.state.post(do="answer", task="M1.1", text="No, right.")
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual(self.task("M1.1").decision, "No, right.")

    def test_an_answer_is_saved_before_the_next_long_step(self):
        self.architecture()
        self.run_loop()
        self.runner.state.post(do="answer", task="M1.1", text="Left.")
        seen = []
        self.build = lambda title, nth: seen.append(json.loads((self.root / ".loop/state.json").read_text())) or built()
        self.run_loop()
        saved = next(task for task in seen[0]["tasks"] if task["id"] == "M1.1")
        self.assertEqual((saved["status"], saved["decision"]), ("ready", "Left."))

    def test_retry_searches_again_instead_of_taking_a_decision(self):
        self.architecture()
        self.papers = [{"id": PAPER.id, "title": PAPER.title, "why": ""}]
        self.registry = papers.Unreachable("no network")
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.registry = {PAPER.id: PAPER}
        self.runner.state.post(do="retry", task="M1.1", text="")
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual((self.task("M1.1").decision, len(self.task("M1.1").papers)), ("", 1))
        self.assertFalse((self.root / ".loop/lessons.md").exists(), "nobody decided anything")

    def test_advice_or_retry_gives_a_stuck_task_all_its_tries_again(self):
        self.build = lambda title, nth: self.write("broken.txt", "x") or built()
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.runner.state.post(do="retry", task="M1.1", text="")
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertEqual(len(self.titles("builder")), 6)
        self.runner.state.post(do="answer", task="M1.1", text="Leave broken.txt out.")
        self.build = lambda title, nth: (self.root / "broken.txt").unlink(missing_ok=True) or built()
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertTrue(any("Leave broken.txt out." in prompt and "Do this task" in prompt for prompt in self.prompts))

    def test_a_dropped_task_no_longer_holds_up_the_milestone(self):
        self.architecture()
        self.run_loop()
        self.runner.state.post(do="drop", task="M1.1", text="")
        self.runner.state.post(do="drop", task="M1.2", text="")
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual(self.titles("builder"), ["separate", "two"])

    def test_a_real_supporting_paper_is_enough(self):
        self.architecture()
        self.papers = [{"id": PAPER.id, "title": "ReAct: synergizing reasoning and acting in language models.", "why": ""}] * 2
        self.registry = {PAPER.id: PAPER}
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertIn(f"Based on {PAPER.id}", self.git("log", "--format=%b"))
        self.assertIn(f'"{self.quote}"', self.git("log", "--format=%b"))
        self.assertIn(PAPER.abstract, (self.root / "docs/research/arxiv-2210-03629.md").read_text())
        self.assertEqual(self.titles("researcher"), ["decide"])
        self.assertEqual(len(self.task("M1.1").papers), 1, "a paper that is named twice counts once")

    def test_a_paper_that_only_comes_close_is_not_enough(self):
        self.architecture()
        self.papers = [{"id": PAPER.id, "title": PAPER.title, "why": ""}]
        self.registry, self.stands = {PAPER.id: PAPER}, "indirect"
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertIn(f"{PAPER.title}: says nothing direct about it", self.task("M1.1").question)
        self.assertEqual(self.titles("researcher"), ["decide", "decide"], "a second search with other words comes first")
        self.assertFalse((self.root / "docs/research").exists())

    def test_support_without_a_real_quote_is_not_enough(self):
        self.architecture()
        self.papers = [{"id": PAPER.id, "title": PAPER.title, "why": ""}]
        self.registry, self.quote = {PAPER.id: PAPER}, "Registries make every system better and faster."
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertEqual(self.task("M1.1").papers, [])

    def test_a_paper_the_validator_left_out_does_not_count(self):
        self.architecture()
        self.papers = [{"id": PAPER.id, "title": PAPER.title, "why": ""}]
        self.registry, self.stands = {PAPER.id: PAPER}, ""
        self.assertEqual(self.run_loop(), NEEDS_PERSON)

    def test_papers_that_disagree_bring_in_a_person(self):
        self.architecture()
        self.papers = [{"id": paper.id, "title": paper.title, "why": ""} for paper in (PAPER, OTHER)]
        self.registry = {PAPER.id: PAPER, OTHER.id: OTHER}
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertIn(f'speaks for it: "{self.quote}"', self.task("M1.1").question)
        self.assertIn(f"{OTHER.title}: speaks against it\n", self.task("M1.1").question, "a quote that is not real is not shown")
        self.assertEqual(self.titles("researcher"), ["decide"], "a second search would not settle it")

    def test_invented_papers_are_never_weighed(self):
        self.architecture()
        self.papers = [{"id": "arXiv:9999.99999", "title": "Made up", "why": ""}, {"id": PAPER.id, "title": "Another title altogether", "why": ""}]
        self.registry = {PAPER.id: PAPER}
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertNotIn(("validator", "decide", "opus"), self.calls)
        self.assertIn("is not in the public registry", self.task("M1.1").question)
        self.assertIn("belongs to another paper", self.task("M1.1").question)

    def test_unreachable_registry_is_said_plainly(self):
        self.architecture()
        self.papers = [{"id": PAPER.id, "title": PAPER.title, "why": ""}]
        self.registry = papers.Unreachable("no network")
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertIn("could not be checked", self.task("M1.1").question)
        self.assertIn("no network. Once it answers again, use `retry`", self.task("M1.1").question)
        self.assertEqual(self.titles("researcher"), ["decide"], "asking again would not help")

    def test_unlabelled_architecture_change_is_caught_by_the_files_it_touches(self):
        self.build = lambda title, nth: self.write("core/a.txt", "x") or built()
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertEqual((self.task("M1.1").why, self.task("M1.1").tries), ("architecture", 0))
        self.assertFalse((self.root / "core").exists())
        self.assertIn("core/a.txt", (self.root / ".loop/patches/M1.1.patch").read_text())

    def test_unlabelled_architecture_change_is_caught_by_the_reviewer(self):
        self.review = lambda title: GOOD_REVIEW | {"architecture_change": True}
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertEqual(self.task("M1.1").why, "architecture")

    # Limits and safety

    def test_money_limit_stops_the_run_and_the_next_run_goes_on(self):
        limits = SETTINGS["limits"] | {"run_usd": 2}
        self.assertEqual(self.run_loop(limits=limits), LIMIT_REACHED)
        self.assertEqual(len(self.calls), 2)
        for _ in range(5):
            code = self.run_loop()
        self.assertEqual(code, FINISHED)

    def test_failed_call_counts_as_a_try(self):
        self.build = lambda title, nth: agent.Reply({}, 1.0, error="Reached maximum budget")
        self.assertEqual(self.run_loop(), NEEDS_PERSON)
        self.assertEqual(self.task("M1.1").error, "Reached maximum budget")

    def test_work_survives_when_claude_goes_down(self):
        def build(title, nth):
            self.write("half.txt", "x")
            raise agent.AgentDown("logged out")

        self.build = build
        with self.assertRaises(agent.AgentDown):
            self.run_loop()
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertIn("half.txt", (self.root / ".loop/patches/M1.1.patch").read_text())

        self.build = lambda title, nth: built()
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertTrue((self.root / "half.txt").exists())

    def test_stopping_it_ends_the_agent_and_saves_the_work(self):
        shutil.copytree(Path(__file__).resolve().parents[1] / "agent_loop", self.root / "agent_loop", ignore=shutil.ignore_patterns("__pycache__"))
        self.write(".gitignore", "__pycache__/\n.loop/lock\nbin/\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "the loop itself")
        self.write("bin/claude", SLOW_CLAUDE)
        (self.root / "bin/claude").chmod(0o755)
        env = {key: value for key, value in os.environ.items() if key not in (agent.INSIDE, "PYTHONDONTWRITEBYTECODE")} | {"PATH": f"{self.root / 'bin'}:{os.environ['PATH']}"}
        for stop in (signal.SIGINT, signal.SIGTERM):
            loop = subprocess.Popen([sys.executable, "-m", "agent_loop", "run"], cwd=self.root, env=env, stdout=subprocess.PIPE, text=True)
            pids = self.root / "bin/pids"
            self.assertTrue(wait_until(pids.exists), "the agent has to be at work first")
            agents = pids.read_text().split()
            pids.unlink()
            loop.send_signal(stop)
            out, _ = loop.communicate(timeout=30)
            self.assertEqual(loop.returncode, 1)
            self.assertIn("Progress is saved", out)
            self.assertEqual(self.git("status", "--porcelain"), "")
            self.assertFalse((self.root / "kernel").exists(), "a leftover folder would fail the next check")
            self.assertIn("half.txt", (self.root / ".loop/patches/M1.1.patch").read_text())
            self.assertTrue(wait_until(lambda: not any(map(is_running, agents)), 5), "an agent must not go on in secret")

    def test_refuses_to_start_on_main_or_with_unsaved_changes_or_a_failing_check(self):
        self.git("switch", "-qc", "main")
        with self.assertRaisesRegex(Refused, "branch of its own"):
            self.run_loop()
        self.git("switch", "-q", "work")
        self.write("mine.txt", "x")
        with self.assertRaisesRegex(Refused, "mine.txt"):
            self.run_loop()
        self.write("broken.txt", "x")
        self.git("add", "-A")
        self.git("commit", "-qm", "broken")
        with self.assertRaisesRegex(Refused, "already fails"):
            self.run_loop()
        self.assertEqual(self.calls, [])

    def test_own_task_joins_the_current_milestone(self):
        runner = Runner(self.root, call=self.call, say=self.said.append)
        runner.state.post(do="add", task="", text="mine")
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual(self.titles("builder"), ["mine", "one", "two"])

    def test_own_task_keeps_the_words_of_the_person_but_not_as_a_title(self):
        words = "Make the button blue, because nobody can find it on the grey page, and check it on a small screen."
        self.runner = Runner(self.root, call=self.call, say=self.said.append)
        self.runner.state.post(do="add", task="", text=words)
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertIn("M1.1: Make the button blue, because nobody can find it on the …", self.git("log", "--format=%s").splitlines())
        for start in ("Plan the work", "Do this task", "Review the change"):
            self.assertTrue(any(prompt.startswith(start) and words in prompt for prompt in self.prompts), start)

    def test_own_task_reopens_a_finished_project(self):
        self.run_loop()
        self.runner.state.post(do="add", task="", text="one more")
        self.assertEqual(self.run_loop(), FINISHED)
        self.assertEqual(self.titles("builder"), ["one", "two", "one more"])


if __name__ == "__main__":
    unittest.main()
