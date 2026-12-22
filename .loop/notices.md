# Notices

## M1.1: Define the module contract in core/

A person is needed, because this changes the architecture, and no research paper settles it.

How should the program find its adapters and plugins?

A) Start-up code registers each one. For: you see which parts load and in what order, and each test gets its own list. Against: one extra line per part.

B) Importing a file adds it to one shared list. For: no start-up line. Against: a forgotten import drops a part, and tests can affect each other.

C) The program scans and finds them. For: new parts appear without editing start-up code. Against: harder to see what will run.

I'd take A, and let each module write only its own shared values. This is engineering judgement: I found no research comparing these options.
What was found:
- arXiv:2101.09077 An Empirical Study of Flaky Tests in Python: says nothing direct about it
- arXiv:2609.14791 Python Import as an Execution Boundary: An Empirical Study of Bugs, Vulnerabilities, and Analysis Gaps: says nothing direct about it
- arXiv:2205.06381 Analyzing Impact of Dependency Injection on Software Maintainability: says nothing direct about it
- The validator's view: None of the abstracts compares explicit registration with an import-filled global registry or automatic discovery: they report on flaky-test causes, bugs from code that runs at import, and a dependency-injection metric, so each needs an added step of inference to bear on this decision.

To go ahead, give your decision: python3 -m agent_loop answer M1.1 "your words"
To let it try again as it is: python3 -m agent_loop retry M1.1
To leave it out: python3 -m agent_loop drop M1.1
