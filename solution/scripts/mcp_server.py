#!/usr/bin/env python3
"""MCP server (stdio, JSON-RPC 2.0, one message per line) that lets Claude read and write the project memory.
No network: it reads and writes files under <project>/.claude/never-say-it-twice/ and runs read-only git."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nsit import instructions, scope, store  # noqa: E402

SERVER_NAME = "memory"
SERVER_VERSION = "1.0.0"
FALLBACK_PROTOCOL = "2025-06-18"

SCOPE_SCHEMA = {
    "type": "object",
    "description": "Where it applies. Leave empty only for rules that hold everywhere in the project. "
                   "A rule about one folder, task or moment must be scoped so it stays out of everything else.",
    "properties": {
        "paths": {"type": "array", "items": {"type": "string"},
                  "description": "Globs relative to the project root, e.g. ['src/payments/**', '*.sql']"},
        "keywords": {"type": "array", "items": {"type": "string"},
                     "description": "Words in the person's request that mean this task, e.g. ['release', 'migration']"},
        "commands": {"type": "array", "items": {"type": "string"},
                     "description": "Regexes on shell commands that mark the moment, e.g. ['^git commit', 'pod install']"},
    },
}
UNTIL_SCHEMA = {
    "type": "object",
    "description": "When it stops applying. Use for temporary rules ('until the redesign is merged', "
                   "'until 2.0 ships', 'this sprint'). The plugin checks it and retires the rule by itself.",
    "properties": {
        "type": {"type": "string", "enum": list(store.UNTIL_TYPES)},
        "value": {"type": "string", "description": "date: YYYY-MM-DD; branch_merged: branch name; tag: glob "
                                                   "such as 'v2.*' (new tags only); file_exists/file_missing: path; "
                                                   "commit: text in a future commit message; manual: the condition in words"},
        "into": {"type": "string", "description": "branch_merged only: target branch, default the main branch"},
        "note": {"type": "string", "description": "The condition as the person said it"},
    },
    "required": ["type"],
}
ENFORCE_SCHEMA = {
    "type": "object",
    "description": "Guard the action that breaks this rule. remind: warn once, then block. block: deny at once "
                   "(use when the rule was already broken or the person asks for a hard stop).",
    "properties": {
        "tool": {"type": "string", "enum": list(store.ENFORCE_TOOLS),
                 "description": "Bash: pattern is a regex on the command. Edit: pattern is a path glob (covers "
                                "Edit, Write, MultiEdit, NotebookEdit)"},
        "pattern": {"type": "string"},
        "command": {"type": "string", "description": "Bash only, preferred: the forbidden command itself, e.g. "
                                                    "'git push --force'. It is matched on the parsed command line, "
                                                    "so sudo, bash -c, flag order and -f/--force do not get around it"},
        "mode": {"type": "string", "enum": list(store.ENFORCE_MODES)},
    },
    "required": ["tool", "pattern"],
}

TOOLS = [
    {
        "name": "remember",
        "description": (
            "Save something the project should never have to be told twice: a decision made in passing, a rule, "
            "or a lesson from a failure. Call it as soon as the person states one, with their reason. "
            "First call returns related memories and CLAUDE.md lines if any exist: then either pass "
            "replaces=[id] to replace an outdated memory, edit the outdated CLAUDE.md line in place instead of "
            "saving a contradicting memory, or call again with checked_conflicts=true if it is truly new. "
            "Never put secrets (keys, tokens, .env values) in any field."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "The rule as one clear instruction, e.g. "
                                                          "'Use pnpm, not npm, for every install and script'"},
                "why": {"type": "string", "description": "The reason behind it, as given. Say 'inferred:' if "
                                                         "the person gave none and you infer it"},
                "kind": {"type": "string", "enum": list(store.KINDS),
                         "description": "decision: agreed in conversation; rule: a standing instruction; "
                                        "lesson: how the project really works, learned from a failure"},
                "quote": {"type": "string", "description": "The person's own words, short, without secrets"},
                "said_by": {"type": "string", "description": "Who said it, if named; default is the git user"},
                "scope": SCOPE_SCHEMA,
                "until": UNTIL_SCHEMA,
                "refs": {"type": "array", "items": {"type": "string"},
                         "description": "Paths or identifiers the rule depends on, e.g. ['src/legacy/Checkout.tsx']. "
                                        "When they move or vanish the plugin flags the rule as stale"},
                "enforce": ENFORCE_SCHEMA,
                "replaces": {"type": "array", "items": {"type": "string"},
                             "description": "Ids of memories this one replaces (they move to the archive)"},
                "written_in": {"type": "string", "description": "If the rule already lives in an instruction "
                                                                "file, its place, e.g. 'CLAUDE.md:12'"},
                "checked_conflicts": {"type": "boolean",
                                      "description": "true after you looked at the related items and it is new"},
            },
            "required": ["text", "why", "kind"],
        },
    },
    {
        "name": "retire",
        "description": "End a memory that no longer applies (its condition is met, the code moved, or the person "
                       "changed their mind). It moves to the archive with the reason.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "reason": {"type": "string"}},
            "required": ["id", "reason"],
        },
    },
    {
        "name": "enforce",
        "description": "Block the action behind a rule that keeps being broken, rather than repeat the reminder. "
                       "Use mode=block when the person says it happened again.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "tool": ENFORCE_SCHEMA["properties"]["tool"],
                           "pattern": {"type": "string"}, "command": ENFORCE_SCHEMA["properties"]["command"],
                           "mode": ENFORCE_SCHEMA["properties"]["mode"]},
            "required": ["id", "tool", "pattern"],
        },
    },
    {
        "name": "recall",
        "description": "Look up project memories by words, by file path, or all of them, including retired ones "
                       "when include_archive is true.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "path": {"type": "string"},
                           "include_archive": {"type": "boolean"}},
        },
    },
    {
        "name": "check_instructions",
        "description": "Find stale, duplicate or contradicting lines in CLAUDE.md and .claude/rules, and memories "
                       "whose files moved. Fix what it finds by editing lines in place.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def project_dir():
    return store.project_root(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())


def format_memory(memory):
    line = "%s [%s] %s\n    why: %s\n    said by %s at %s; applies to %s" % (
        memory["id"], memory["kind"], memory["text"], memory["why"], memory.get("said_by"), memory.get("said_at"),
        memory.get("applies_to") or scope.describe(memory))
    if memory.get("enforce"):
        line += "\n    guarded (%s): %s %s" % (memory["enforce"]["mode"], memory["enforce"]["tool"],
                                               memory["enforce"]["pattern"])
    if memory.get("status") and memory["status"] != "active":
        line += "\n    %s: %s" % (memory["status"], memory.get("retired_because") or memory.get("replaced_by", ""))
    return line


def tool_remember(args):
    root = project_dir()
    if not args.get("replaces") and not args.get("checked_conflicts"):
        related = store.conflicts_for(root, args.get("text", ""))
        if related:
            lines = ["Not saved yet. These already cover something close:"]
            for item in related:
                flag = " (same)" if item["same"] else (" (OPPOSITE: may contradict)" if item["opposite"] else "")
                lines.append("- %s%s: %s" % (item["where"], flag, item["text"]))
            lines.append("Then: if a memory above is outdated, call remember again with replaces=[its id]. If a "
                         "CLAUDE.md or rules line is outdated, edit that line in place (one line, no contradicting "
                         "copy) and save the memory with written_in set to that place. If it is the same, do "
                         "nothing. If it is new, call again with checked_conflicts=true.")
            return "\n".join(lines), False
    memory, notes = store.add(root, args)
    text = "Saved %s. It applies to %s." % (memory["id"], memory["applies_to"])
    if notes:
        text += " " + "; ".join(notes) + "."
    if memory.get("enforce"):
        text += " Guarded: %s." % memory["enforce"]["mode"]
    return text, False


def tool_retire(args):
    memory = store.retire(project_dir(), args.get("id", ""), args.get("reason", ""))
    return "Retired %s: %s" % (memory["id"], memory["text"]), False


def tool_enforce(args):
    memory = store.set_enforce(project_dir(), args.get("id", ""),
                               {"tool": args.get("tool"), "pattern": args.get("pattern"),
                                "command": args.get("command"), "mode": args.get("mode")})
    return "Now guarding %s (%s): %s" % (memory["id"], memory["enforce"]["mode"], memory["text"]), False


def tool_recall(args):
    root = project_dir()
    memories = list(store.load(root)["memories"])
    if args.get("include_archive"):
        memories += store.load_archive(root)["memories"]
    query, path = (args.get("query") or "").strip(), (args.get("path") or "").strip()
    if path:
        rel = scope.relative(root, path) or path
        memories = [m for m in memories if scope.is_global(m) or scope.path_applies(m, rel)]
    if query:
        memories = [m for m in memories if store.similarity(query, m["text"] + " " + m["why"]) > 0
                    or query.lower() in (m["text"] + m["why"]).lower()]
    if not memories:
        return "No memories match.", False
    return "\n".join(format_memory(m) for m in memories), False


def tool_check_instructions(_args):
    root = project_dir()
    lines = []
    for finding in instructions.lint(root):
        lines.append("- %s: %s%s\n    %s" % (finding["where"], finding["problem"],
                                            (" (" + finding["hint"] + ")") if finding.get("hint") else "",
                                            finding["text"]))
    for memory in store.load(root)["memories"]:
        for problem in store.stale_refs(root, memory.get("refs")):
            lines.append("- memory %s: refers to %s, which is gone%s\n    %s" % (
                memory["id"], problem["ref"], (", moved to " + problem["moved_to"]) if problem["moved_to"] else "",
                memory["text"]))
    return ("\n".join(lines) if lines else "Instruction files and memories look clean."), False


HANDLERS = {
    "remember": tool_remember,
    "retire": tool_retire,
    "enforce": tool_enforce,
    "recall": tool_recall,
    "check_instructions": tool_check_instructions,
}


def handle(message):
    method = message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion") or FALLBACK_PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": "Project memory: call remember when the person states a decision, rule or reason, "
                            "or when a failure teaches how the project works.",
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        name = params.get("name")
        handler = HANDLERS.get(name)
        if not handler:
            raise LookupError("unknown tool %s" % name)
        try:
            text, is_error = handler(params.get("arguments") or {})
        except store.StoreError as error:
            text, is_error = str(error), True
        return {"content": [{"type": "text", "text": text}], "isError": is_error}
    raise LookupError("method not found: %s" % method)


def main():
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            message = json.loads(raw)
        except ValueError:
            continue
        if "id" not in message:
            continue  # notification
        try:
            reply = {"jsonrpc": "2.0", "id": message["id"], "result": handle(message)}
        except LookupError as error:
            reply = {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": str(error)}}
        except Exception as error:  # keep the server alive; report the failure to the client
            reply = {"jsonrpc": "2.0", "id": message["id"],
                     "error": {"code": -32603, "message": "internal error: %s" % type(error).__name__}}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
