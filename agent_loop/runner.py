"""The loop: take the next task, do one step on it, save, repeat."""

from __future__ import annotations

import textwrap
import time
from collections.abc import Callable
from pathlib import Path

from agent_loop import agent, check, config, papers, proc, prompts, roles
from agent_loop.git import Git, GitError
from agent_loop.state import State, Task

FINISHED, NEEDS_PERSON, LIMIT_REACHED = 0, 2, 3
SMALLEST_CALL_USD = 0.05
WHY = {
    "architecture": "this changes the architecture, and no research paper settles it",
    "stuck": "the loop can't get any further with this",
}
STANDS = {"supports": "speaks for it", "opposes": "speaks against it", "indirect": "says nothing direct about it"}


class Refused(Exception):
    """The loop can't start safely."""


class Stop(Exception):
    """A limit was reached. Progress is saved, so the next run goes on from here."""


class CallFailed(Exception):
    """One agent call gave no usable answer."""


class Runner:
    def __init__(self, root: Path, call: Callable = agent.call, lookup: Callable = papers.lookup, say: Callable = print):
        self.root, self.call, self.lookup, self.say = root, call, lookup, say
        self.settings = config.load(root)
        self.limits = self.settings["limits"]
        self.roles = roles.load(root)
        self.owners = [role for role in self.roles.values() if role.can_edit]
        self.git = Git(root)
        self.state = State(root)
        self.spent = 0.0
        self.tests = 0
        self.deadline = 0.0

    # The loop

    def run(self, steps: int | None = None) -> int:
        self.check_start()
        self.plant_milestones()
        self.deadline = time.monotonic() + self.limits["run_minutes"] * 60
        code = FINISHED
        try:
            while steps is None or steps > 0:
                self.read_messages()
                task = self.next_task()
                if task is None:
                    break
                self.step(task)
                self.save()
                steps = None if steps is None else steps - 1
        except Stop as stop:
            code = LIMIT_REACHED
            self.say(f"Stopped: {stop}. Run it again to go on from here.")
        finally:
            self.save()
            self.git.commit("Save the progress of the agent loop")
        waiting = [task for task in self.active() if task.status == "blocked"]
        for task in waiting:
            self.say("\n" + notice(task))
        if all(task.closed for task in self.active()):
            self.say("\nAll milestones are finished.")
        self.say(f"\nSpent ${self.spent:.2f} in this run and ${self.state.spent:.2f} in total.")
        return code or (NEEDS_PERSON if waiting else FINISHED)

    def check_start(self) -> None:
        if self.git.branch() in ("", "main", "master"):
            raise Refused("The loop commits its work, so give it a branch of its own first: git switch -c loop-work")
        unsaved = self.git.unsaved()
        if unsaved:
            raise Refused(f"Commit or stash these changes first, so the loop can tell its work from yours:\n{unsaved}")
        result = check.run(self.root)
        if not result.ok:
            raise Refused(f"The check already fails, so the loop could not tell its own mistakes apart. Fix this first:\n{result.report}")
        self.tests = result.tests

    def plant_milestones(self) -> None:
        """One task per milestone. The goals are read again on every run, so edits in loop.json count."""
        for milestone in self.settings["milestones"]:
            task = self.state.tasks.setdefault(milestone["id"].split("-")[0], Task(milestone["id"].split("-")[0], milestone["id"]))
            task.title, task.detail, task.done_when = milestone["id"], milestone["goal"], milestone["done_when"]

    def active(self) -> list[Task]:
        """Every task that belongs to a milestone in loop.json, in working order."""
        return [task for milestone in self.settings["milestones"] for task in self.state.family(milestone["id"].split("-")[0])]

    def next_task(self) -> Task | None:
        """The first task of the current milestone that can move. Later milestones wait for it."""
        current = next((task for task in self.active() if not task.depth and not task.closed), None)
        for task in self.state.family(current.id) if current else []:
            if task.status == "waiting" and all(step.closed for step in self.state.children(task)):
                return task
            if task.status in ("new", "ready") and all(self.state.tasks[needed].closed for needed in task.needs):
                return task
        return None

    def step(self, task: Task) -> None:
        try:
            if task.status == "new":
                self.plan(task)
            elif task.status == "waiting":
                self.review_goal(task)
            elif task.kind == "architecture" and not self.state.own_evidence(task):
                self.research(task)
            else:
                self.work(task)
        except CallFailed as error:
            self.fail(task, str(error))

    def save(self) -> None:
        self.state.save()
        waiting = [notice(task) for task in self.active() if task.status == "blocked"]
        text = "\n".join(waiting) or "Nothing needs a person right now.\n"
        (self.state.folder / "notices.md").write_text(f"# Notices\n\n{text}", encoding="utf-8")

    # One kind of step each

    def plan(self, task: Task) -> None:
        steps = self.state.children(task)
        deepest = task.depth >= self.limits["split_depth"]
        patch = self.state.patch(task)
        saved_work = f"\nUnfinished work from an earlier try is in `.loop/patches/{patch.name}`. Name it in the steps that can reuse it.\n" if patch.exists() else ""
        prompt = prompts.plan(task, self.state.evidence(task), steps, self.owners, deepest, saved_work)
        plan = self.ask(task, "orchestrator", "plans", prompt, prompts.plan_shape(self.owners, fewest=0 if steps else 1))["steps"]
        if deepest and len(plan) > 1:
            self.fail(task, "The plan still has several steps, but this task can't be divided any further.")
        elif not plan and task.tries:  # asking both again would give the same two answers
            self.block(task, "stuck", f"The orchestrator sees nothing left to plan, but the last result was not accepted.\n\n{task.error}")
        elif len(plan) == 1 and task.depth and not steps:
            task.detail, task.done_when, task.owner = plan[0]["detail"], plan[0]["done_when"], plan[0]["owner"]
            if plan[0]["kind"] == "architecture":
                task.kind = "architecture"
            task.status = "ready"
        else:
            ids = [f"{task.id}.{len(steps) + position}" for position in range(1, len(plan) + 1)]
            for position, step in enumerate(plan):
                split = step["split_further"] and task.depth + 1 < self.limits["split_depth"]
                self.state.tasks[ids[position]] = Task(
                    id=ids[position], title=step["title"], detail=step["detail"], done_when=step["done_when"],
                    owner=step["owner"], kind=step["kind"], status="new" if split else "ready",
                    needs=[ids[needed] for needed in step["needs"] if needed < position],
                )
                self.say(f"{ids[position]}  planned for {step['owner']}: {step['title']}")
            task.status = "waiting"

    def research(self, task: Task) -> None:
        evidence, looked_at, question = self.state.evidence(task), [], ""
        for _ in range(self.limits["research_rounds"]):
            answer = self.ask(task, "researcher", "looks for papers on", prompts.research(task, evidence, looked_at), prompts.RESEARCH)
            question = answer["question"]
            real, trouble = self.confirm(answer["papers"], looked_at)
            opposed = self.weigh(task, evidence, real, looked_at) if real else False
            if task.papers:
                return
            if opposed or trouble:  # searching more would not settle it
                break
        self.block(task, "architecture", question + prompts.section("What was found:", looked_at))

    def confirm(self, claims: list[dict], looked_at: list[str]) -> tuple[dict[papers.Paper, str], str]:
        """The papers that the public registry knows under the claimed title, each with the researcher's note."""
        real, trouble = {}, ""
        for claim in claims:
            name = f"{claim['id']} {claim['title']}"
            try:
                paper = self.lookup(claim["id"])
            except papers.Unreachable as error:
                trouble = str(error)
                looked_at.append(f"{name}: could not be checked")
                continue
            if paper is None:
                looked_at.append(f"{name}: is not in the public registry")
            elif not papers.same_title(paper.title, claim["title"]):
                looked_at.append(f"{name}: that ID belongs to another paper, '{paper.title}'")
            else:
                real[paper] = claim["why"]
        if trouble:
            looked_at.append(f"{trouble}. Once it answers again, use `retry`, and the search starts over.")
        return real, trouble

    def weigh(self, task: Task, evidence: list[str], real: dict[papers.Paper, str], looked_at: list[str]) -> bool:
        """Accept the papers when an abstract speaks for the decision and none speaks against it. Tell if one does."""
        answer = self.ask(task, "validator", "weighs the papers for", prompts.weigh(task, evidence, real), prompts.weigh_shape(real))
        verdicts = {verdict["id"]: verdict for verdict in answer["verdicts"]}
        supporting, opposed = {}, False
        for paper in real:
            verdict = verdicts.get(paper.id, {"stands": "indirect", "quote": ""})
            stands, quote = verdict["stands"], verdict["quote"] if papers.quotes(paper, verdict["quote"]) else ""
            if stands == "supports" and not quote:
                stands = "indirect"
            if stands == "supports":
                supporting[paper] = quote
            opposed = opposed or stands == "opposes"
            shown = f': "{quote}"' if quote and stands != "indirect" else ""
            looked_at.append(f"{paper.id} {paper.title}: {STANDS[stands]}{shown}")
        looked_at.append(f"The validator's view: {answer['reason']}")
        if supporting and not opposed:
            for paper in supporting:
                papers.save(self.root, paper)
            task.papers = [f'{paper.id} {paper.title} ({paper.file}): "{quote}"' for paper, quote in supporting.items()]
            self.save()
            self.git.commit(f"{task.id}: Save the research behind a decision\n\n{answer['reason']}", papers.LIBRARY)
        return opposed

    def work(self, task: Task) -> None:
        role, patch, start = self.roles[task.owner], self.state.patch(task), self.git.head()
        last_try = task.tries + 1 >= self.limits["tries_per_task"]
        model = max(role.model, self.settings["last_try_model"], key=roles.MODELS.index) if last_try else role.model
        restored, saved_work = True, ""
        if patch.exists():
            restored = self.git.apply(patch)
            saved_work = "\nYour unfinished work from the last try is back in the working tree.\n" if restored else (
                f"\nYour unfinished work from the last try is in `.loop/patches/{patch.name}`. "
                "It no longer fits the code, so read it and reuse what is still right.\n"
            )
        try:
            prompt = prompts.work(task, self.state.evidence(task), self.settings, saved_work)
            answer = self.ask(task, role.name, "works on", prompt, prompts.WORK, model)
            self.git.stage(start)
            self.judge(task, answer, f"{role.name} ({model})", patch)
        finally:
            if task.status != "done":
                self.git.stage(start)
                if not self.git.save_patch(patch, leave_out=self.settings["guarded"]) and restored:
                    patch.unlink(missing_ok=True)
            self.git.clean()

    def judge(self, task: Task, answer: dict, author: str, patch: Path) -> None:
        """Accept the staged work only when the rules, the check and the reviewer all agree."""
        if answer["outcome"] == "not_done":
            return self.fail(task, answer["summary"], replan=True)
        guarded = self.git.changed(self.settings["guarded"])
        if guarded:
            return self.fail(task, f"These files have to stay as they are, because the loop relies on them to judge the work: {', '.join(guarded)}")
        evidence = self.state.evidence(task)
        if self.git.changed(self.settings["architecture"]) and not evidence:
            return self.needs_evidence(task)
        result = check.run(self.root)
        if not result.ok:
            return self.fail(task, f"The check failed:\n{result.report}")
        if result.tests < self.tests:
            return self.fail(task, f"Only {result.tests} tests ran, and there were {self.tests} before. Bring the missing tests back.")

        if not self.git.save_patch(patch, leave_out=[]):
            patch.unlink(missing_ok=True)
        prompt = prompts.review(task, evidence, author, f".loop/patches/{patch.name}", result.tests)
        review = self.ask(task, "validator", "reviews", prompt, prompts.REVIEW)
        if review["architecture_change"] and not self.state.own_evidence(task):
            return self.needs_evidence(task)
        if not review["approved"]:
            return self.fail(task, f"The reviewer did not accept it:\n{prompts.lines(review['problems'])}")
        self.accept(task, answer, author, patch, result.tests)

    def accept(self, task: Task, answer: dict, author: str, patch: Path, tests: int) -> None:
        task.status, task.error, task.summary = "done", "", answer["summary"]
        patch.unlink(missing_ok=True)
        if answer["lesson"]:
            self.state.remember(f"{task.id} {task.title}: {answer['lesson']}")
        self.save()
        own = [*task.papers, *([f"a person decided: {task.decision}"] if task.decision else [])]
        message = f"{task.id}: {task.title}\n\n{task.summary}\n\nBuilt by {author} and reviewed by validator.\n"
        message += "".join(f"Based on {source}\n" for source in own)
        try:
            self.git.commit(f"{message}\nCo-Authored-By: Claude <noreply@anthropic.com>")
        except GitError as error:
            task.status = "ready"
            return self.fail(task, f"Git refused the commit:\n{error}")
        self.tests = tests
        self.say(f"{task.id}  done and committed, {tests} tests pass")

    def review_goal(self, task: Task) -> None:
        prompt = prompts.review_goal(task, self.state.evidence(task), self.state.children(task))
        review = self.ask(task, "validator", "checks the goal of", prompt, prompts.GOAL_REVIEW)
        if not review["approved"]:
            return self.fail(task, f"Still missing:\n{prompts.lines(review['missing'])}", replan=True)
        task.status, task.error, task.summary = "done", "", review["summary"]
        self.state.patch(task).unlink(missing_ok=True)
        self.say(f"{task.id}  goal reached: {task.summary}")
        self.save()
        self.git.commit(f"{task.id}: Reach the goal of {task.title}\n\n{task.summary}")

    # What a step can lead to

    def ask(self, task: Task, name: str, doing: str, prompt: str, schema: dict, model: str = "") -> dict:
        role = self.roles[name]
        model = model or role.model
        left = self.limits["run_usd"] - self.spent
        if left < SMALLEST_CALL_USD:
            raise Stop(f"this run reached its limit of ${self.limits['run_usd']}")
        if time.monotonic() > self.deadline:
            raise Stop(f"this run reached its limit of {self.limits['run_minutes']} minutes")
        self.say(f"{task.id}  {name} ({model}) {doing}: {task.title}")
        reply = self.call(
            self.root, role, prompt, schema, model=model, usd=min(self.limits["call_usd"], left),
            minutes=self.limits["call_minutes"], commands=self.settings["commands"],
        )
        self.spent += reply.usd
        self.state.spent += reply.usd
        self.state.log(
            task=task.id, role=name, model=model, doing=doing, usd=round(reply.usd, 4),
            session=reply.session, error=reply.error, answer=reply.data,
        )
        if reply.error:
            raise CallFailed(reply.error)
        return reply.data

    def fail(self, task: Task, error: str, replan: bool = False) -> None:
        task.tries += 1
        task.error = error
        self.say(f"{task.id}  not accepted, try {task.tries} of {self.limits['tries_per_task']}: {textwrap.shorten(error, 200, placeholder=' …')}")
        self.state.log(task=task.id, failed=error)
        if task.tries >= self.limits["tries_per_task"]:
            self.block(task, "stuck", error)
        elif replan:
            task.status = "new"

    def needs_evidence(self, task: Task) -> None:
        task.kind = "architecture"
        task.detail += f"\n\nThe work so far already makes this architecture decision. It is in `.loop/patches/{task.id}.patch`."
        self.say(f"{task.id}  changes the architecture, so it needs evidence first")

    def block(self, task: Task, why: str, question: str) -> None:
        task.status, task.why, task.question = "blocked", why, question
        self.say(f"{task.id}  needs a person, because {WHY[why]}")
        self.state.log(task=task.id, blocked=why, question=question)
        self.save()  # before the notice goes out, so that it can be answered at once
        if self.settings["notify_command"]:
            done = proc.run(["sh", "-c", self.settings["notify_command"]], self.root, minutes=1, stdin=notice(task))
            if done.code:
                self.say(f"The notify command failed: {(done.err or done.out).strip()}")

    # Messages from a person

    def read_messages(self) -> None:
        messages = self.state.take_messages()
        for message in messages:
            self.state.log(person=message)
            task = self.state.tasks.get(message.get("task", ""))
            if message["do"] == "add":
                self.add(message["text"])
            elif message["do"] == "drop" and task:
                for each in self.state.family(task.id):
                    if not each.closed:
                        each.status = "dropped"
                        self.state.patch(each).unlink(missing_ok=True)
            elif message["do"] in ("answer", "retry") and task and not task.closed:
                task.status, task.tries = "ready" if task.why == "architecture" else "new", 0
                if message["do"] == "answer" and task.why == "architecture":
                    task.decision = message["text"]
                    self.state.remember(f"{task.id} {task.title}: a person decided: {task.decision}")
                elif message["do"] == "answer":
                    task.advice.append(message["text"])
        if messages:
            self.save()

    def add(self, text: str) -> None:
        """Put a person's own task into the current milestone, or into the last one when all are finished."""
        milestones = [task for task in self.active() if not task.depth]
        home = next((task for task in milestones if not task.closed), milestones[-1])
        task = Task(f"{home.id}.{len(self.state.children(home)) + 1}", textwrap.shorten(text, 60, placeholder=" …"), advice=[text])
        self.state.tasks[task.id] = task
        if home.closed:
            home.status = "waiting"
        self.say(f"{task.id}  added: {task.title}")


def notice(task: Task) -> str:
    go_on = "To go ahead, give your decision" if task.why == "architecture" else "To help it, give your advice"
    return (
        f"## {task.id}: {task.title}\n\nA person is needed, because {WHY[task.why]}.\n\n{task.question.strip()}\n\n"
        f'{go_on}: python3 -m agent_loop answer {task.id} "your words"\n'
        f"To let it try again as it is: python3 -m agent_loop retry {task.id}\n"
        f"To leave it out: python3 -m agent_loop drop {task.id}\n"
    )
