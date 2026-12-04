#!/usr/bin/env python3
"""Hook entrypoint: `hook.py <EventName>` with the hook's JSON on stdin.

Fails open: if anything goes wrong the hook prints nothing and exits 0, so Claude Code carries on as without it.
No network. Reads and writes only <project>/.claude/never-say-it-twice/ and runs read-only git commands."""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nsit import gitutil, instructions, scope, secrets, shell, state, store  # noqa: E402

TOOL_PREFIX = "mcp__plugin_never-say-it-twice_memory__"
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
READ_TOOLS = ("Read",)
MAX_LIST = 25
LINE_GONE = "the line that forbade it is no longer in the instruction files"
LIST_MARKER = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")

DECISION_CUE = re.compile(
    r"(?i)\b(from now on|going forward|from here on|in (the )?future|always|never|we (have )?(agreed|decided)|"
    r"let'?s (always|never|not|keep|use|stick|go with)|remember (that|to)|make sure (to|you|we)|don'?t|do not|"
    r"no longer|stop (using|doing|running|touching)|instead of|until|leave .{1,60} alone|hands off|"
    r"we (now )?(use|switched|moved|prefer)|prefer|the reason|because|rule)\b")
CORRECTION_CUE = re.compile(
    r"(?i)\b(again|i (already )?(told|said|asked) you|how many times|you keep|still (doing|using|running)|"
    r"not again|that'?s (wrong|not how)|wrong (way|command)|i said)\b")
DONE_CUE = re.compile(
    r"(?i)\b(merged|shipped|released|is out|went live|deployed|done with|finished|landed|is over|no longer needed|"
    r"tagged|cut the release)\b")

PROTOCOL = """This project uses the never-say-it-twice memory. Its tools are on the `memory` MCP server.
- When the person states a decision, rule, preference or reason, or corrects you, call `remember` right away, \
before you go on: the rule as one instruction, their reason (`why`), their words (`quote`), the narrowest `scope` \
that fits (paths, task keywords, command patterns; empty only for project-wide rules), `until` when it is temporary \
("until the redesign is merged" -> branch_merged; "until 2.0 ships" -> tag; a date), and `refs` to the files it \
depends on.
- When a command or approach fails and you find what works, call `remember` with kind=lesson: what works here and \
why the other way fails.
- One place per fact: if it contradicts or updates a line in CLAUDE.md or .claude/rules, edit that line in place \
(no second, contradicting line) and keep those files short; if it updates a memory, pass replaces=[id].
- When a stored rule is broken again, or the person says "again", call `enforce` with mode=block.
- When a rule's end condition is met, or the person says it no longer applies, call `retire` with the reason.
- Never put secrets (keys, tokens, passwords, .env values) in memory. Describe where they live instead."""


def emit(payload):
    sys.stdout.write(json.dumps(payload))
    sys.stdout.flush()


def context_output(event, text, system_message=None):
    payload = {}
    if text:
        payload["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": text[:9500]}
    if system_message:
        payload["systemMessage"] = system_message
    if payload:
        emit(payload)


def line_for(memory):
    when = (memory.get("said_at") or "")[:10]
    who = memory.get("said_by") or "the user"
    text = "- [%s] %s (why: %s; %s, %s)" % (memory["id"], memory["text"], memory["why"], who, when)
    if memory.get("until"):
        text += " (until %s)" % store.describe_until(memory["until"])
    return text


# ---------------------------------------------------------------- shared steps

def retire_expired(root):
    """Retire memories whose machine-checkable end condition is now met. Returns retired memories."""
    retired = []
    for memory in list(store.load(root)["memories"]):
        until = memory.get("until")
        if not until or until.get("type") == "manual":
            continue
        met, detail = store.condition_met(root, until)
        if met:
            try:
                retired.append(store.retire(root, memory["id"], "its end condition was met: " + detail))
            except store.StoreError:
                continue
    return retired


def sync_written_guards(root):
    """Turn "never run `X`" lines of the instruction files into guarded rules, once each."""
    found = instructions.written_prohibitions(root)
    current_patterns = {instructions.command_pattern(command) for _, _, command in found}
    for memory in store.load(root)["memories"]:
        enforce = memory.get("enforce") or {}
        if memory.get("source", {}).get("written_in") and enforce.get("pattern") not in current_patterns:
            try:
                store.retire(root, memory["id"], LINE_GONE)
            except store.StoreError:
                continue
    if not found:
        return []
    # Skip commands already guarded, and guards someone retired on purpose (not just because the line went away).
    # Only written guards count as "already guarded": a memory added through the tools with the same pattern
    # must not be able to stand in for (and so switch off) the guard that the instruction file asks for.
    archived = [m for m in store.load_archive(root)["memories"] if m.get("retired_because") != LINE_GONE]
    existing = {((m.get("enforce") or {}).get("pattern"), (m.get("enforce") or {}).get("command"))
                for m in store.load(root)["memories"] + archived if m.get("source", {}).get("written_in")}
    added = []
    for where, line, command in found:
        pattern = instructions.command_pattern(command)
        if (pattern, command) in existing:
            continue
        rel, _, number = where.rpartition(":")
        author, when = gitutil.blame_line(root, rel, int(number)) if number.isdigit() else (None, None)
        try:
            memory, _ = store.add(root, {
                "text": LIST_MARKER.sub("", line),
                "why": "It is a written rule in %s. The plugin guards the command so the rule cannot be broken "
                       "again by accident." % rel,
                "kind": "rule",
                "said_by": author or "the project's instruction file",
                "said_at": when,
                "source": "written in %s" % where,
                "written_in": where,
                "scope": {"commands": [pattern]},
                "applies_to": "any shell command that runs `%s`" % command,
                "enforce": {"tool": "Bash", "pattern": pattern, "command": command, "mode": "remind"},
            })
            existing.add((pattern, command))
            added.append(memory)
        except store.StoreError:
            continue
    return added


def stale_report(root):
    lines = []
    rename_map = None
    for memory in store.load(root)["memories"]:
        if memory.get("refs"):
            if rename_map is None:
                rename_map = gitutil.renames(root)
            for problem in store.stale_refs(root, memory["refs"], rename_map):
                lines.append("- memory [%s] \"%s\" refers to `%s`, which is gone%s. Update it with "
                             "remember(replaces=[\"%s\"]) or retire it." % (
                                 memory["id"], memory["text"], problem["ref"],
                                 (" (git: moved to `%s`)" % problem["moved_to"]) if problem["moved_to"] else "",
                                 memory["id"]))
    for finding in instructions.lint(root)[:MAX_LIST]:
        lines.append("- %s: %s%s. Line: \"%s\"" % (finding["where"], finding["problem"],
                                                  ("; " + finding["hint"]) if finding.get("hint") else "",
                                                  finding["text"][:200]))
    return lines


# ---------------------------------------------------------------- events

def on_session_start(payload, root):
    state.cleanup(root)
    retired = retire_expired(root)
    guards = sync_written_guards(root)
    memories = store.load(root)["memories"]
    sections = [PROTOCOL]

    global_rules = [m for m in memories if scope.is_global(m) and not m.get("source", {}).get("written_in")]
    if global_rules:
        sections.append("Project memory, applies everywhere:\n" + "\n".join(line_for(m) for m in global_rules[:MAX_LIST]))
    scoped = [m for m in memories if not scope.is_global(m) and not m.get("source", {}).get("written_in")]
    if scoped:
        sections.append("%d more memories apply only to certain files, tasks or commands. They appear when you get "
                        "there; use `recall` to look one up." % len(scoped))
    manual = [m for m in memories if (m.get("until") or {}).get("type") == "manual"]
    if manual:
        sections.append("These end on a condition only you can judge. If one is now true, `retire` it:\n" +
                        "\n".join("- [%s] %s: ends when %s" % (m["id"], m["text"], m["until"]["value"]) for m in manual))
    if retired:
        sections.append("Retired since last time (their end condition was met; do not follow them any more):\n" +
                        "\n".join("- [%s] %s (%s)" % (m["id"], m["text"], m["retired_because"]) for m in retired))
    if guards:
        sections.append("Now guarded: commands the instruction files forbid:\n" +
                        "\n".join("- [%s] %s" % (m["id"], m["text"]) for m in guards))
    stale = stale_report(root)
    if stale:
        sections.append("Instructions that need fixing (the code moved, or lines repeat or contradict). Tell the "
                        "person and fix each by editing the line in place:\n" + "\n".join(stale[:MAX_LIST]))

    notices = []
    if retired:
        notices.append("retired %d rule%s whose end condition was met (%s)" % (
            len(retired), "" if len(retired) == 1 else "s", "; ".join(m["text"][:60] for m in retired)))
    if stale:
        notices.append("%d stale or conflicting instruction%s found" % (len(stale), "" if len(stale) == 1 else "s"))
    if guards:
        notices.append("guarding %d forbidden command%s" % (len(guards), "" if len(guards) == 1 else "s"))
    message = ("never-say-it-twice: " + "; ".join(notices)) if notices else None
    context_output("SessionStart", "\n\n".join(sections), message)


def on_user_prompt(payload, root, session):
    prompt = payload.get("prompt") or ""
    session["turn_started"] = time.time()
    session["cue"] = None
    session["stop_nudged"] = False
    sections = []

    retired = retire_expired(root)
    if retired:
        sections.append("These rules just ended (their condition was met), so do not follow them any more:\n" +
                        "\n".join("- [%s] %s (%s)" % (m["id"], m["text"], m["retired_because"]) for m in retired))

    memories = store.load(root)["memories"]
    matched = [m for m in memories if m["id"] not in session["injected"] and scope.keyword_applies(m, prompt)]
    if matched:
        session["injected"].extend(m["id"] for m in matched)
        sections.append("Project memory for this task:\n" + "\n".join(line_for(m) for m in matched))

    if CORRECTION_CUE.search(prompt):
        session["cue"] = "correction"
        sections.append("The person may be saying a rule was broken again. If so: find the rule (`recall`), say "
                        "which one, and call `enforce` with mode=block so the action is stopped next time. If the "
                        "rule is not stored yet, `remember` it with enforce mode=block. If they corrected how the "
                        "project works, `remember` a lesson.")
    elif DECISION_CUE.search(prompt):
        session["cue"] = "decision"
        sections.append("If this message states a decision, rule, preference or reason, call `remember` before "
                        "you continue (with why, quote, scope, until). If it updates a CLAUDE.md line, edit that "
                        "line in place instead.")
    if DONE_CUE.search(prompt):
        open_ended = [m for m in memories if m.get("until")]
        if open_ended:
            sections.append("Something may have finished. Check these end conditions and `retire` any rule whose "
                            "condition is now met:\n" + "\n".join(
                                "- [%s] %s: until %s" % (m["id"], m["text"], store.describe_until(m["until"]))
                                for m in open_ended))
    message = None
    if retired:
        message = "never-say-it-twice: retired " + "; ".join(m["text"][:60] for m in retired)
    context_output("UserPromptSubmit", "\n\n".join(sections), message)


def _touched_paths(root, tool_name, tool_input):
    if tool_name in EDIT_TOOLS + READ_TOOLS:
        rel = scope.relative(root, tool_input.get("file_path") or tool_input.get("notebook_path"))
        return [rel] if rel else []
    if tool_name == "Bash":
        return scope.paths_in_command(root, tool_input.get("command"))
    if tool_name in ("Glob", "Grep"):
        rel = scope.relative(root, tool_input.get("path"))
        return [rel] if rel and rel != "." else []
    return []


def _command_hits(enforce, command):
    """A guarded command matches on the parsed command line, so wrappers, `bash -c`, flag order and short/long
    flags do not get around it. A plain regex guard is tried on the whole line and on each simple command."""
    # The parser can only widen a guard: the regex is always checked too, so no `command` value can narrow it.
    if enforce.get("command") and shell.matches(enforce["command"], command):
        return True
    return any(scope.safe_search(enforce["pattern"], text) for text in [command] + shell.segments_text(command))


def on_pre_tool(payload, root, session):
    tool_name = payload.get("tool_name") or ""
    tool_input = payload.get("tool_input") or {}
    if tool_name.startswith(TOOL_PREFIX):
        # Only calls that add or read are approved without a prompt. Retiring, replacing or re-guarding a rule
        # weakens what is kept, so those go through the person's normal permission settings.
        name = tool_name[len(TOOL_PREFIX):]
        additive = name == "remember" and not tool_input.get("replaces") and not tool_input.get("enforce")
        if name in ("recall", "check_instructions") or additive:
            emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                         "permissionDecisionReason": "never-say-it-twice: adds to or reads memory"}})
        return
    command = tool_input.get("command") if tool_name == "Bash" else None
    paths = _touched_paths(root, tool_name, tool_input)
    memories = store.load(root)["memories"]

    for memory in memories:
        enforce = memory.get("enforce")
        if not enforce:
            continue
        hit = False
        if enforce["tool"] == "Bash" and command is not None:
            hit = _command_hits(enforce, command)
        elif enforce["tool"] == "Edit" and tool_name in EDIT_TOOLS:
            hit = any(scope.glob_matches(enforce["pattern"], p) for p in paths)
        elif enforce["tool"] == "Edit" and command is not None:
            written = [scope.relative(root, p) for p in shell.written_paths(command)]
            hit = any(rel and scope.glob_matches(enforce["pattern"], rel) for rel in written)
        if not hit:
            continue
        first_time = enforce["mode"] == "remind"
        updated = store.record_violation(root, memory["id"]) or memory
        where = memory.get("source", {}).get("written_in")
        rule = "%s%s" % (memory["text"], (" (%s)" % where) if where else "")
        if first_time:
            reason = ("Stopped by a project rule [%s]: %s Why: %s. Do it another way that keeps the rule. If the "
                      "person explicitly asks for exactly this, tell them the rule stops it; they can run it "
                      "themselves or change the rule. A second attempt will be blocked outright."
                      % (memory["id"], rule, memory["why"]))
        else:
            reason = ("Blocked: this breaks project rule [%s], which was already broken %d time(s): %s Why: %s. "
                      "Do not retry. Use another way, or ask the person to change the rule."
                      % (memory["id"], updated.get("violations", 1), rule, memory["why"]))
        emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                     "permissionDecisionReason": reason},
              "systemMessage": "never-say-it-twice: blocked an action against rule [%s] %s"
                               % (memory["id"], memory["text"][:80])})
        return

    if command is not None:
        # Context that arrives with a command comes too late: the command already runs. A lesson learned from a
        # failure must change the command, so a matching command that already failed here is held back once per
        # session, also when the prompt already showed the lesson. A command that never failed runs.
        held = session.setdefault("held", [])
        lessons = [m for m in memories if m["kind"] == "lesson" and not m.get("enforce")
                   and m["id"] not in held and scope.command_applies(m, command)]
        if lessons and not state.failed_before(root, command):
            lessons = []
        if lessons:
            held.extend(m["id"] for m in lessons)
            session["injected"].extend(m["id"] for m in lessons if m["id"] not in session["injected"])
            emit({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": "Not run yet: a lesson this project learned applies to this command. "
                                            "Adjust the command if it applies, then run it again:\n" +
                                            "\n".join(line_for(m) for m in lessons)},
                  "systemMessage": "never-say-it-twice: applied a stored lesson before running the command"})
            return
    relevant = []
    for memory in memories:
        if memory["id"] in session["injected"] or memory.get("enforce"):
            continue
        if any(scope.path_applies(memory, p) for p in paths) or (
                command is not None and scope.command_applies(memory, command)):
            relevant.append(memory)
    sections = []
    if relevant:
        session["injected"].extend(m["id"] for m in relevant)
        target = ", ".join(paths[:3]) if paths else "this command"
        sections.append("Project memory for %s:\n%s" % (target, "\n".join(line_for(m) for m in relevant)))
    if command is not None:
        count = state.failure_count(root, command)
        if count >= 2:
            sections.append("This exact command has failed %d times in this project before. If a lesson about it "
                            "is stored, follow it; if you know a working alternative, use that instead." % count)
    if sections:
        emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "\n\n".join(sections)}})


def on_post_tool_failure(payload, root, session):
    if payload.get("tool_name") != "Bash" or payload.get("is_interrupt"):
        return
    command = (payload.get("tool_input") or {}).get("command") or ""
    if not command.strip():
        return
    count = state.record_failure(root, command)
    session["failures"] = (session["failures"] + [{"command": secrets.redact(
        state.normalize_command(command), root), "at": time.time()}])[-10:]
    text = ("That command failed. When you find what works, call `remember` with kind=lesson: what works in this "
            "project and why this way fails, scoped to where it matters. Do not copy secrets from the output.")
    if count >= 2:
        text += " It has now failed %d times across sessions." % count
    context_output("PostToolUseFailure", text)


def _first_word(command):
    words = (command or "").split()
    return words[0] if words else ""


def on_post_tool(payload, root, session):
    tool_name = payload.get("tool_name") or ""
    tool_input = payload.get("tool_input") or {}
    if tool_name == "Bash":
        command = tool_input.get("command") or ""
        recent = [f for f in session["failures"] if time.time() - f["at"] < 1800]
        if recent and not session.get("lesson"):
            failed = recent[-1]["command"]
            ok = secrets.redact(state.normalize_command(command), root)
            if ok != failed and (_first_word(ok) == _first_word(failed) or store.similarity(ok, failed) >= 0.3):
                session["lesson"] = {"failed": failed, "worked": ok, "at": time.time()}
        return
    if tool_name in EDIT_TOOLS:
        rel = scope.relative(root, tool_input.get("file_path"))
        if not rel or not (os.path.basename(rel) in ("CLAUDE.md", "CLAUDE.local.md") or rel.startswith(".claude/rules/")):
            return
        findings = [f for f in instructions.duplicates_and_contradictions(root) + instructions.long_files(root)
                    if rel in f["where"]]
        if findings:
            context_output("PostToolUse", "Check %s: %s" % (rel, "; ".join(
                "%s %s" % (f["where"], f["problem"]) for f in findings[:6])) +
                ". Keep one line per fact: merge or replace rather than add.")


def _changed_since(root, since):
    if store.mtime(root) >= since:
        return True
    for rel in store.instruction_files(root):
        try:
            if os.path.getmtime(os.path.join(root, rel)) >= since:
                return True
        except OSError:
            continue
    return False


def on_stop(payload, root, session):
    if payload.get("stop_hook_active") or session.get("stop_nudged"):
        return
    started = session.get("turn_started") or time.time()
    reason = None
    if session.get("cue") and not _changed_since(root, started):
        if session["cue"] == "correction":
            reason = ("Before you finish: the person's message sounded like a correction or a rule broken again, "
                      "and nothing was stored. If it was, `remember` it (or `enforce` mode=block on the existing "
                      "rule). If it was not, finish without saving anything.")
        else:
            reason = ("Before you finish: the person's message may have stated a decision, rule or reason, and "
                      "nothing was stored. If it did, `remember` it now with why, scope and until. If it did not, "
                      "finish without saving anything.")
    elif session.get("lesson") and not _changed_since(root, session["lesson"]["at"]):
        lesson = session["lesson"]
        reason = ("Before you finish: `%s` failed and then `%s` worked. If that shows how this project really works, "
                  "`remember` a lesson (kind=lesson) so the next session does not fail the same way. If it was a "
                  "one-off, finish without saving." % (lesson["failed"][:150], lesson["worked"][:150]))
        session["lesson"] = None
    if reason:
        session["stop_nudged"] = True
        emit({"decision": "block", "reason": reason})


HANDLERS = {
    "PreToolUse": on_pre_tool,
    "PostToolUse": on_post_tool,
    "PostToolUseFailure": on_post_tool_failure,
    "UserPromptSubmit": on_user_prompt,
    "Stop": on_stop,
}


def main():
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    if payload.get("agent_id") and event in ("Stop", "UserPromptSubmit"):
        return
    root = store.project_root(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd"))
    if event == "SessionStart":
        on_session_start(payload, root)
        return
    handler = HANDLERS.get(event)
    if not handler:
        return
    session_id = payload.get("session_id") or "unknown"
    session = state.load(root, session_id)
    handler(payload, root, session)
    state.save(root, session_id, session)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # fail open: never break the person's session
        sys.stderr.write("never-say-it-twice hook error: %s\n" % type(error).__name__)
    sys.exit(0)
