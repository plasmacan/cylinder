# AI assistants

Cylinder publishes a skill file that teaches an AI coding assistant how to write Cylinder apps:

**<https://plasmacan.github.io/cylinder/SKILL.md>**

## Why Cylinder suits coding assistants

An AI coding assistant works by listing files, searching them, and reading what it finds, all within a
limited amount of context. The properties that make a Cylinder project
[easy for people to work on at any size](large-applications.md#why-it-scales) matter even more to an
assistant, because every file it reads unnecessarily is context it cannot spend on the task.

In the maintainers' experience, Cylinder is among the most efficient frameworks to build large projects in
with an assistant. These are the reasons:

-   **The route table is the thing an assistant navigates best.** An assistant finds code with `ls`, glob,
    and grep. In Cylinder the handler for `/foo/bar` is at a path it can compute. In a framework that
    registers routes in code, it has to trace decorators, blueprints, or URL configuration across files,
    and a wrong guess costs context.
-   **Each change needs very little context.** A handler is one small file with one `main()`, and its
    signature lists everything it depends on. The framework has no ambient state for the assistant to
    remember: no application context, no thread-local globals, and no middleware order.
-   **Complexity grows by adding files, not by growing central ones.** A large site stays a sum of small
    independent problems. There is no registration file to edit, and handlers cannot import each other, so
    they never become entangled.
-   **There are few ways to do each thing.** Over a large codebase, an assistant drifts between idioms when
    a framework offers several. Cylinder offers very few, and the skill file names one style where there is
    a choice.
-   **The feedback loop is tight.** A handler is loaded when it is requested, so the loop is edit, then
    `curl`, with no restart, and a traceback points at one file. Changes to ordinary modules that handlers
    import do need a restart, which
    [a reloading server](operations.md#restarting-automatically-during-development) handles during
    development.

## Installing it

For [Claude Code](https://claude.com/claude-code), save the file as a project skill:

```bash
mkdir -p .claude/skills/cylinder
curl -o .claude/skills/cylinder/SKILL.md https://plasmacan.github.io/cylinder/SKILL.md
```

Commit that directory and everyone who works on the project gets it. To make it available in all your
projects, use `~/.claude/skills/cylinder` instead.

For other assistants, add the file wherever that tool reads project instructions, or paste the link into
the conversation and ask the assistant to read it.
