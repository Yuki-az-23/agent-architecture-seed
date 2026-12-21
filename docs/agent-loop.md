# The agent loop

The loop takes the milestones in `loop.json` and works through them one by one. For each milestone it plans the steps, lets the right role build each step, checks the result, has a second role review it, and commits it. Then it takes the next step. It asks you only when it can't decide well without you.

## How one round goes

```mermaid
flowchart TD
    M["Take the next milestone"] --> P["orchestrator plans the steps"]
    P --> T["Take the next step"]
    T --> Q{"Is it an architecture decision?"}
    Q -- no --> W["The owner role builds it"]
    Q -- yes --> R["researcher looks for papers"]
    R --> V{"Does a real paper settle it?"}
    V -- yes --> W
    V -- no --> H["Notice to a person"]
    H -- "your answer" --> W
    W --> C{"Does the check pass?"}
    C -- no --> W
    C -- yes --> A{"Does the validator accept it?"}
    A -- no --> W
    A -- yes --> G["Commit"]
    G --> T
    T -- "no steps left" --> D{"Is the goal reached?"}
    D -- no --> P
    D -- yes --> M
```

A milestone is simply a big task. When a step is still too big, it is split into smaller steps that go through the same loop. That is what makes the loop recursive, and `split_depth` in `loop.json` is what makes the splitting end.

## Starting it

Read the goals in `loop.json` first, because the loop builds what they say. Give it a branch of its own with `git switch -c loop-work`, because it commits its work and refuses to run on `main`. Then start it with `python3 -m agent_loop run`. To watch it carefully the first time, use `python3 -m agent_loop run --steps 1`, which only plans the first milestone, and look at the plan with `python3 -m agent_loop status`.

You can stop it at any moment with Ctrl-C. Everything it knows is saved in `.loop/`, and unfinished work is kept as a patch in `.loop/patches/`, so the next `run` goes on from the same place. To give it a task of your own, use `python3 -m agent_loop add "what you want"`.

## When it needs you

There are two cases. The first is an architecture decision that no research paper settles. The second is a task the loop can't get any further with, usually because it failed on every allowed try.

The loop then writes a notice to `.loop/notices.md`, goes on with the steps that don't depend on the answer, and ends with exit code 2 when nothing else is left to do. A notice says what has to be decided, what was already looked at, and which command answers it. `python3 -m agent_loop answer M1.2 "your decision"` lets the task go on with your words as its instruction. `python3 -m agent_loop retry M1.2` lets it try again as it is, which helps when you fixed something outside, such as the network. `python3 -m agent_loop drop M1.2` leaves it out. You can answer while the loop is running.

To get notices on your phone or in a chat, put a command in `notify_command` in `loop.json`. It receives the text of each notice on its standard input.

## What counts as an architecture decision

Three things look for it, because one alone would miss some. The planner marks a step when it changes the core contract, a boundary between subsystems, or how parts talk to each other. The loop itself looks at the files that changed, and everything listed under `architecture` in `loop.json` counts. The reviewer reads the finished change and can still say that it makes a new decision. If any of the three finds one, the work is set aside until there is a paper or an answer from you.

A paper counts only after three tests. The loop looks up its arXiv ID or DOI in the public registry, so an invented paper is dropped. The title has to match that ID. Then the `validator` reads the real abstract and copies the sentence that speaks for the decision, and the loop checks that the sentence is really there. A paper that only comes close doesn't count, and one paper that speaks against the decision is enough to bring the question to you. Accepted papers are saved in `docs/research/`, so later decisions find them first. When the registry can't be reached, no paper can be confirmed, so the question comes to you.

## Which model does what

Each role names its own `model` and `tools` at the top of its file in `.claude/agents/`, and that is the only place to change them. Planning, architecture, the kernel, order execution and review run on `opus`, because a mistake there spreads into everything that follows. The other builders and the `researcher` run on `sonnet`, which is strong enough for work that gets checked and reviewed. `docs-maintainer` runs on `haiku`, the cheapest one. The last try of a failing task moves up to `last_try_model`, so a person is asked only after a stronger model has failed too.

`fable` is stronger than `opus` and costs twice as much per word. Nothing uses it until you write it into a role or into `last_try_model`.

## How it looks things up

Agents don't get the whole project pushed into their instructions. They search it when they need a fact, with `python3 -m agent_loop search "a few words"`, and search again with other words when the first result doesn't help. This is what people call agentic RAG: the agent decides when to look something up, judges what it found, and looks again.

The search covers the code, the docs, the saved papers and `.loop/lessons.md`, where finished tasks leave what later ones should know. It matches words, not meaning, and needs no database and no extra key. That works well at this size, because the agent supplies the other wordings. If the project grows to thousands of files, `agent_loop/search.py` is the one file to replace.

## What keeps it honest

`python3 -m agent_loop check` runs every command under `checks` in `loop.json`, and CI runs the same one. Add your own there when the project grows. A step is accepted only when the check passes, no test has disappeared, and the reviewer agrees. The files under `guarded`, such as the loop, its settings and the role files, can't be changed by the loop, because otherwise it could make its own exam easier. Agents also can't write into `.loop/`, because an answer from you has to come from you.

## What stops it

The limits are in `loop.json`. `run_usd` and `run_minutes` end a run, `call_usd` and `call_minutes` end a single agent call, and `tries_per_task` ends the attempts at one task. A run that hits a limit ends with exit code 3, and the next `run` goes on. A call that is already going may finish first, so a run can end slightly above its limit.

`.loop/journal.jsonl` has one line for every call, with the role, the model, the cost and the session. `claude --resume` with that session shows everything the agent did.

## What it does not do

It never pushes, merges or deploys. That stays with you.

It is not a sandbox. Apart from simple file commands inside the project, agents may only run the commands under `commands` in `loop.json`. But they can write tests, and the check runs those tests with your user's rights. Run the loop in a container or on a separate machine when that matters.

It needs Python 3.11 or newer, Claude Code installed and signed in, Linux or macOS, and network access to `export.arxiv.org` and `api.crossref.org` for the papers.
