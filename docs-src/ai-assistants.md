# AI assistants

Cylinder publishes a skill file that teaches an AI coding assistant how to write Cylinder apps:

**<https://plasmacan.github.io/cylinder/SKILL.md>**

Cylinder is a good match for coding assistants for the same reasons it is easy for people. The whole
routing model fits in a paragraph, a request goes to exactly one file, and what a handler depends on is
written in its signature. An assistant does not have to search a codebase to learn where `/foo/bar` is
handled.

## What the skill file is

`SKILL.md` is a short Markdown file in the
[Agent Skills](https://docs.claude.com/en/docs/agents-and-tools/agent-skills/overview) format. It has two
parts:

-   **The essentials.** The project layout, the filename rules, the handler parameters, the rules that
    commonly trip people up, and a table of symptoms and causes for debugging. This is enough for most
    tasks.
-   **References.** A table of links to the pages of this documentation as raw Markdown. The assistant
    fetches a page only when a task needs that level of detail, so it does not load the whole documentation
    up front.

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

| Page             | Raw Markdown                                                       |
| ---------------- | ------------------------------------------------------------------ |
| [Quickstart][q]  | <https://plasmacan.github.io/cylinder/_sources/quickstart.md.txt>  |
| [Routing][r]     | <https://plasmacan.github.io/cylinder/_sources/routing.md.txt>     |
| [Handlers][h]    | <https://plasmacan.github.io/cylinder/_sources/handlers.md.txt>    |
| [Hooks][k]       | <https://plasmacan.github.io/cylinder/_sources/hooks.md.txt>       |
| [Errors][e]      | <https://plasmacan.github.io/cylinder/_sources/errors.md.txt>      |
| [Composition][c] | <https://plasmacan.github.io/cylinder/_sources/composition.md.txt> |
| [JSON APIs][j]   | <https://plasmacan.github.io/cylinder/_sources/json-apis.md.txt>   |
| [Testing][t]     | <https://plasmacan.github.io/cylinder/_sources/testing.md.txt>     |
| [Operations][o]  | <https://plasmacan.github.io/cylinder/_sources/operations.md.txt>  |
| [Reference][f]   | <https://plasmacan.github.io/cylinder/_sources/reference.md.txt>   |
| [Security][s]    | <https://plasmacan.github.io/cylinder/_sources/security.md.txt>    |
| [Changelog][l]   | <https://plasmacan.github.io/cylinder/_sources/changelog.md.txt>   |

[q]: quickstart.md
[r]: routing.md
[h]: handlers.md
[k]: hooks.md
[e]: errors.md
[c]: composition.md
[j]: json-apis.md
[t]: testing.md
[o]: operations.md
[f]: reference.md
[s]: security.md
[l]: changelog.md
