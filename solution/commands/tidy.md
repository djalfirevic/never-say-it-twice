---
description: Clean the instructions - fix stale, duplicate and contradicting lines in CLAUDE.md, rules and memory
---
Call the `check_instructions` tool of the `memory` MCP server.

For each finding:
- A stale line (a file, script or make target that moved or is gone): edit that line in place to match the code now. Check the code first; do not guess.
- A duplicate: keep one line, remove the other.
- Two lines that contradict: keep the one that matches the code and the latest decision (ask the person if you cannot tell), and remove or rewrite the other.
- A memory whose files moved: call `remember` with replaces=[its id] and the updated text, or `retire` it if it no longer applies.
- A file that is too long: merge lines that say the same thing; move rules that apply to one folder into `.claude/rules/<topic>.md` with a `paths:` list.

Then list what you changed in a few lines.
