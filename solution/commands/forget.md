---
description: Retire a project memory that no longer applies
argument-hint: "<memory id or words that identify it> [reason]"
---
Find the memory the person means by "$ARGUMENTS": use `recall` from the `memory` MCP server with the words, or the id directly. If more than one could match, show them and ask which one.

Then call `retire` with its id and the reason the person gave (ask for one if there is none). Confirm in one line what was retired and why.
