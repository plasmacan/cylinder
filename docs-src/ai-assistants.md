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

## What the skill file is

`SKILL.md` is a short Markdown file in the
[Agent Skills](https://docs.claude.com/en/docs/agents-and-tools/agent-skills/overview) format. It has two
parts:

-   **The essentials.** The project layout, the filename rules, the handler parameters, the order a request
    runs in, the rules that commonly trip people up, what Cylinder leaves to other libraries, how to do the
    common tasks, and a table of symptoms and causes for debugging. This is enough for most tasks.
-   **References.** A list of links to the pages that someone building an app reads, as raw Markdown. The
    assistant fetches a page only when a task needs that level of detail, so it does not load the whole
    documentation up front.

The references are the same files this site is built from, so they are always as current as the site. Every
page is kept under 500 lines so that loading one is cheap.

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

## The raw pages

Every page of this documentation is also available as plain Markdown. Take the page's address, drop the
trailing slash, and put `_sources/` before the page name and `.md.txt` after it:

| Page             | Raw Markdown                                                              |
| ---------------- | ------------------------------------------------------------------------- |
| [Quickstart][q]  | <https://plasmacan.github.io/cylinder/_sources/quickstart.md.txt>         |
| [Routing][r]     | <https://plasmacan.github.io/cylinder/_sources/routing.md.txt>            |
| [Handlers][h]    | <https://plasmacan.github.io/cylinder/_sources/handlers.md.txt>           |
| [Hooks][k]       | <https://plasmacan.github.io/cylinder/_sources/hooks.md.txt>              |
| [Errors][e]      | <https://plasmacan.github.io/cylinder/_sources/errors.md.txt>             |
| [Composition][c] | <https://plasmacan.github.io/cylinder/_sources/composition.md.txt>        |
| [JSON APIs][j]   | <https://plasmacan.github.io/cylinder/_sources/json-apis.md.txt>          |
| [Large apps][a]  | <https://plasmacan.github.io/cylinder/_sources/large-applications.md.txt> |
| [Testing][t]     | <https://plasmacan.github.io/cylinder/_sources/testing.md.txt>            |
| [Operations][o]  | <https://plasmacan.github.io/cylinder/_sources/operations.md.txt>         |
| [Deployment][d]  | <https://plasmacan.github.io/cylinder/_sources/deployment.md.txt>         |
| [Reference][f]   | <https://plasmacan.github.io/cylinder/_sources/reference.md.txt>          |
| [Security][s]    | <https://plasmacan.github.io/cylinder/_sources/security.md.txt>           |
| [Limits][m]      | <https://plasmacan.github.io/cylinder/_sources/limits.md.txt>             |
| [Changelog][l]   | <https://plasmacan.github.io/cylinder/_sources/changelog.md.txt>          |
| [Older][n]       | <https://plasmacan.github.io/cylinder/_sources/changelog-older.md.txt>    |

[q]: quickstart.md
[r]: routing.md
[h]: handlers.md
[k]: hooks.md
[e]: errors.md
[c]: composition.md
[j]: json-apis.md
[a]: large-applications.md
[t]: testing.md
[o]: operations.md
[d]: deployment.md
[f]: reference.md
[s]: security.md
[m]: limits.md
[l]: changelog.md
[n]: changelog-older.md
