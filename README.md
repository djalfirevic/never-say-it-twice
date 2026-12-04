# never-say-it-twice

A Claude Code plugin that gives Claude a project memory. It keeps what was agreed and why, ends rules when their condition is met, brings each rule up only where it applies, learns from failures, keeps `CLAUDE.md` clean, and blocks an action when a written rule keeps getting broken.

Plain Python 3 (standard library only) and git. **No network calls and no model calls**: all the judgment is done by the Claude session you are already running; the plugin gives it hooks, a memory store and five tools.

## Install

```
/plugin marketplace add djalfirevic/never-say-it-twice
/plugin install never-say-it-twice@never-say-it-twice
```

Or try it from a checkout: `claude --plugin-dir /full/path/to/solution`, or `./try-plugin ~/some-project`.

Needs macOS or Linux, `git` and `python3` (on macOS it comes with the Xcode command line tools, the same package that gives you git). If `python3` is missing the hooks do nothing and Claude Code works as without the plugin.

## What it does

| Job | How |
|---|---|
| **Remember what was agreed, and why** | When you state a decision ("from now on…", "don't… until…", "because…"), the `UserPromptSubmit` hook asks Claude to call `remember`. Each memory keeps the rule, the reason, your words, who said it (git user) and when. If Claude ends the turn without saving, the `Stop` hook asks once more. `SessionStart` brings the project-wide memories back in every new session. |
| **Know when a rule stops applying** | A memory can carry an end condition: a date, a branch being merged, a new release tag, a file appearing or going, a commit message, or a condition in words. The hooks check it with git at session start and on every prompt and retire the rule by themselves, saying so. Memories list the files they depend on (`refs`); when one moves, git rename detection names the new place and Claude is asked to update the rule. `CLAUDE.md` lines that name a missing file, `npm run` script or make target are reported the same way. |
| **Apply a rule only where it belongs** | Scoped memories are *not* loaded at session start. A path-scoped rule arrives (once per session) when Claude reads, edits or runs a command on a matching file; a task rule when your prompt names the task; a moment rule when a matching command is about to run. |
| **Learn from what went wrong** | When a shell command fails (`PostToolUseFailure`), Claude is asked to record a lesson once it finds what works. If a failed command is followed by a working one and nothing was recorded, the `Stop` hook names both and asks for the lesson. In a later session the lesson comes back with a prompt about its topic, and a command that already failed in this project is held back once (`PreToolUse` deny) with the lesson, so Claude changes it before it runs; a command that never failed runs. A command that has failed twice gets a warning before it runs again. |
| **Keep the instructions clean** | `remember` first looks for memories and `CLAUDE.md` / `.claude/rules` lines about the same thing and returns them; Claude then replaces the old memory (`replaces`) or edits the old line in place, instead of adding a contradicting one. After any edit to an instruction file, the hook reports duplicates, contradicting pairs and files over 150 lines. `/never-say-it-twice:tidy` fixes everything at once. |
| **Stop a rule being broken again** | Lines like ``Never run `git push --force`.`` in `CLAUDE.md` become guarded rules. The first attempt is stopped with a reminder; from then on the action is blocked outright (`PreToolUse` deny) with the rule and its reason. Guards match the parsed command line, so `sudo`, `env`, `bash -c`, `$(...)`, flag order and `-f`/`--force` do not get around them. Any memory can be guarded the same way, for shell commands or for files (a glob; it also covers shell writes such as `>`, `sed -i`, `cp`, `mv`, `rm`). When you say "again", Claude switches the rule to block. |

**Secrets are never kept.** Every write is checked against key and token formats, `NAME=value` assignments to secret-like names, and the values in the project's `.env` files; a match is refused and Claude is asked to describe where the secret lives instead. Failed commands are stored redacted, and command output is never stored.

### Commands

- `/never-say-it-twice:memory [words or path]`: what the project remembers, why, who said it, where it applies, what was retired.
- `/never-say-it-twice:tidy`: fix stale, duplicate and contradicting instructions.
- `/never-say-it-twice:forget <id or words>`: retire a memory, with a reason.

### Tools (MCP server `memory`, stdio, local)

`remember`, `retire`, `enforce`, `recall`, `check_instructions`. The plugin's `PreToolUse` hook approves only the calls that add or read memory (`remember` without `replaces`, `recall`, `check_instructions`). Calls that weaken what is kept (`retire`, `enforce`, `remember` with `replaces`) go through your normal permission settings.

## What it writes, and where

All inside the project, under `.claude/never-say-it-twice/`:

| File | What | Commit it? |
|---|---|---|
| `memory.json` | Active memories: text, why, quote, who, when, source, scope, end condition, refs, guard and violation count | Yes: it is the team's memory |
| `archive.json` | Retired and replaced memories, with the reason and what replaced them | Yes |
| `.gitignore` | Ignores `state/` and `.lock` | Yes |
| `state/session-*.json` | Per-session scratch: which memories were already shown, the last prompt's cue, recent failed commands (redacted). Deleted after 3 days | No (ignored) |
| `state/failures.json` | How often each command failed (redacted) | No (ignored) |

It also edits `CLAUDE.md` and `.claude/rules/*.md`, through Claude's normal edit tool, so you see and accept every change. Nothing is written outside the project, and nothing is sent anywhere.

Network calls: none. The hooks run `git` read-only commands (`log`, `tag`, `blame`, `ls-files`, `merge-base`, `config user.name`) on the local repository.

## How it's built

```
solution/
  .claude-plugin/plugin.json   manifest, declares the MCP server
  hooks/hooks.json             SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, PostToolUseFailure, Stop
  scripts/hook.py              one entrypoint for all hook events; fails open
  scripts/mcp_server.py        the memory tools (JSON-RPC over stdio)
  scripts/nsit/                store, scope matching, end conditions, instruction-file checks, secret guard
  commands/                    memory, tidy, forget
  tests/test_nsit.py           unit tests and end-to-end hook and MCP tests on temporary git repos
```

Run the tests: `python3 -m unittest discover -s solution/tests -v`

## Hackathon entry

Built for the Proxify "Never say it twice" challenge. The work log is in `.worklog/`.
