---
description: Show the project memory - what was agreed, why, by whom, where it applies, and what was retired
argument-hint: "[words or a file path to filter by]"
---
Call the `recall` tool of the `memory` MCP server with include_archive=true. If the person gave "$ARGUMENTS", pass it as `path` when it looks like a file path, otherwise as `query`.

Show the result as a short list grouped into: applies everywhere, applies only somewhere (say where), guarded commands, retired or replaced (with the reason). Keep each memory to one or two lines with its id, its reason, who said it and when. Do not change anything.
