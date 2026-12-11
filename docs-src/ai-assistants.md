# AI assistants

Cylinder publishes a skill file that teaches an AI coding assistant how to write Cylinder apps:

**<https://plasmacan.github.io/cylinder/SKILL.md>**

The same text is also at <https://plasmacan.github.io/cylinder/llms.txt>, the name some tools look for.

## Why Cylinder suits coding assistants

An assistant works in a limited amount of context, so what makes a project
[easy for people to work on](index.md#why-cylinder) matters even more to it. It finds the file for a URL by
building its path, finds the hooks that run for it by listing the directories above, reads small handlers
whose signatures list what they are passed, and sees an edit take effect on the next request. Cylinder also
has few ways to do each thing, and the skill file names one style where there is a choice, so an assistant
does not drift between idioms over a large codebase.

The [`cylinder` command](cli.md) answers the same questions in one step: which files run for a URL, and
what in the webapp is wrong. It reads the files and runs none of the app, so an assistant can be left to
run it whenever it likes.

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
