# AI assistants

Cylinder publishes a skill file that teaches an AI coding assistant how to write Cylinder apps:

**<https://plasmacan.github.io/cylinder/SKILL.md>**

The same text is also at <https://plasmacan.github.io/cylinder/llms.txt>, the name some tools look for.

## Why Cylinder suits coding assistants

An AI coding assistant works by listing files, searching them, and reading what it finds, all within a
limited amount of context. The properties that make a Cylinder project
[easy for people to work on](index.md#why-cylinder) matter even more to an assistant, because every file it
reads unnecessarily is context it cannot spend on the task.

-   **The route table is the thing an assistant navigates best.** An assistant finds code with `ls`, glob,
    and grep. In Cylinder the handler for `/foo/bar` is at a path it can work out, or is a placeholder or a
    `.tree.` file above it that a listing shows. In a framework that registers routes in code, it has to
    trace decorators, blueprints, or URL configuration across files, and a wrong guess costs context.
-   **Each change needs very little context.** A handler is one small file with one `main()`, whose
    signature lists what it is passed. Those values come from `app_map()` or from the hooks in the
    directories above it, which run in the order of those directories. The framework has no ambient state
    for the assistant to remember: no application context and no thread-local globals.
-   **Complexity grows by adding files, not by growing central ones.** A large site stays a sum of small
    independent problems. Adding a page edits no other file, and handlers cannot import each other, so what
    two of them share sits in a module where it can be read.
-   **There are few ways to do each thing.** Over a large codebase, an assistant drifts between idioms when
    a framework offers several. Cylinder offers very few, the skill file names one style where there is a
    choice, and `cylinder check` warns when code strays from the layout.
-   **The feedback loop is tight.** A handler is loaded when it is requested, so the loop is edit, then
    `curl`, with no restart, and a traceback points at one file. Changes to ordinary modules that handlers
    import do need a restart, which
    [a reloading server](operations.md#restarting-automatically-during-development) handles during
    development.
-   **It can check its work without running anything.** `cylinder explain GET /users/123` prints every file
    that runs for a request, in order, with what each `main()` is passed, so the assistant reads those
    files and no others. `cylinder check` reads the whole webapp and names the slips that would be a 500,
    or a file that never runs, before any request is sent. The [`cylinder` command](cli.md) imports
    nothing, runs nothing, and writes nothing, so an assistant can run it after every edit without asking.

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
