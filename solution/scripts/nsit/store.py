"""The memory store: one JSON file of active memories, one of retired ones, both in the project.

Layout, under <project>/.claude/never-say-it-twice/:
  memory.json    active memories (commit it: it is the team's shared memory)
  archive.json   retired and replaced memories, kept for the record of who agreed what
  state/         per-session scratch state, git-ignored, never holds raw text
"""
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import tempfile

from . import gitutil, secrets

STORE_DIRNAME = os.path.join(".claude", "never-say-it-twice")
KINDS = ("decision", "rule", "lesson")
UNTIL_TYPES = ("date", "branch_merged", "tag", "file_exists", "file_missing", "commit", "manual")
ENFORCE_TOOLS = ("Bash", "Edit")
ENFORCE_MODES = ("remind", "block")
BLOCK_AFTER_VIOLATIONS = 1  # one reminder that was ignored, then block

STOPWORDS = set("""
a an and are as at be been but by can do does for from has have if in into is it its of on or so than that the
their then there these this those to too was we were when where which while who why will with you your our us
use using used always never dont don't not no only should must please make sure all any each every just also
file files code project run running when before after until because about via per new old
""".split())


class StoreError(Exception):
    """A request the store refuses, with a message meant for Claude."""


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def project_root(start=None):
    start = start or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    return gitutil.toplevel(start) or os.path.abspath(start)


def store_dir(project_dir):
    return os.path.join(project_dir, STORE_DIRNAME)


def _ensure_dir(project_dir):
    directory = store_dir(project_dir)
    os.makedirs(os.path.join(directory, "state"), exist_ok=True)
    ignore = os.path.join(directory, ".gitignore")
    if not os.path.exists(ignore):
        with open(ignore, "w", encoding="utf-8") as handle:
            handle.write("# Per-session scratch state of the never-say-it-twice plugin\nstate/\n.lock\n")
    return directory


@contextlib.contextmanager
def locked(project_dir):
    directory = _ensure_dir(project_dir)
    with open(os.path.join(directory, ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield directory
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def memory_path(project_dir):
    return os.path.join(store_dir(project_dir), "memory.json")


def archive_path(project_dir):
    return os.path.join(store_dir(project_dir), "archive.json")


def load(project_dir):
    data = _read_json(memory_path(project_dir), {})
    data.setdefault("memories", [])
    data.setdefault("failures", [])
    return data


def load_archive(project_dir):
    data = _read_json(archive_path(project_dir), {})
    data.setdefault("memories", [])
    return data


def save(project_dir, data):
    data["about"] = ("Project memory kept by the never-say-it-twice Claude Code plugin. "
                     "Each memory says what was agreed, why, who said it and when, and where it applies.")
    data["updated_at"] = now_iso()
    ordered = {"about": data["about"], "updated_at": data["updated_at"], "memories": data["memories"],
               "failures": data.get("failures", [])}
    write_json(memory_path(project_dir), ordered)


def save_archive(project_dir, archive):
    archive["about"] = "Retired and replaced memories of the never-say-it-twice plugin, kept for the record."
    write_json(archive_path(project_dir), {"about": archive["about"], "memories": archive["memories"]})


def mtime(project_dir):
    try:
        return os.path.getmtime(memory_path(project_dir))
    except OSError:
        return 0.0


# ---------------------------------------------------------------- similarity

def tokens(text):
    words = re.findall(r"[A-Za-z0-9_./@-]+", (text or "").lower())
    return {w.strip("./-") for w in words if len(w.strip("./-")) >= 3 and w.strip("./-") not in STOPWORDS}


NEGATION = re.compile(r"(?i)\b(never|don't|dont|do not|no longer|stop|avoid|without|not|instead of)\b")


def polarity(text):
    return -1 if NEGATION.search(text or "") else 1


def similarity(a, b):
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / float(min(len(ta), len(tb)))


def normalize(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


# ---------------------------------------------------------------- validation

def _clean_list(value, name):
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise StoreError("%s must be a list of strings" % name)
    return [v.strip() for v in value if v.strip()]


def _validate_until(until, project_dir):
    if not until:
        return None
    if not isinstance(until, dict) or until.get("type") not in UNTIL_TYPES:
        raise StoreError("until.type must be one of: " + ", ".join(UNTIL_TYPES))
    kind, value = until["type"], (until.get("value") or "").strip()
    if not value and kind != "tag":
        raise StoreError("until.value is required for until.type=%s" % kind)
    clean = {"type": kind, "value": value}
    if kind in ("branch_merged", "tag") and value and not gitutil.safe_ref(value):
        raise StoreError("until.value must be a plain branch name or tag pattern (no leading '-' or spaces)")
    if until.get("into") and not gitutil.safe_ref(until["into"].strip()):
        raise StoreError("until.into must be a plain branch name")
    if kind == "date":
        try:
            datetime.date.fromisoformat(value[:10])
        except ValueError:
            raise StoreError("until.value for a date must be YYYY-MM-DD")
    if kind == "branch_merged" and until.get("into"):
        clean["into"] = until["into"].strip()
    if kind == "tag":
        clean["value"] = value or "*"
        clean["tags_before"] = gitutil.tags_matching(project_dir, clean["value"])
    if kind == "commit":
        clean["since"] = now_iso()
    if until.get("note"):
        clean["note"] = until["note"].strip()
    return clean


def _validate_enforce(enforce):
    if not enforce:
        return None
    if not isinstance(enforce, dict):
        raise StoreError("enforce must be an object with tool and pattern")
    tool = enforce.get("tool") or "Bash"
    if tool not in ENFORCE_TOOLS:
        raise StoreError("enforce.tool must be Bash (pattern is a regex on the command) "
                         "or Edit (pattern is a path glob; covers Edit, Write, MultiEdit, NotebookEdit)")
    pattern = (enforce.get("pattern") or "").strip()
    if not pattern:
        raise StoreError("enforce.pattern is required")
    if tool == "Bash":
        try:
            re.compile(pattern)
        except re.error as error:
            raise StoreError("enforce.pattern is not a valid regex: %s" % error)
    mode = enforce.get("mode") or "remind"
    if mode not in ENFORCE_MODES:
        raise StoreError("enforce.mode must be remind or block")
    clean = {"tool": tool, "pattern": pattern, "mode": mode}
    if tool == "Bash" and (enforce.get("command") or "").strip():
        clean["command"] = enforce["command"].strip()
    return clean


def _new_id(text):
    digest = hashlib.sha1((text + now_iso() + str(os.getpid())).encode("utf-8")).hexdigest()
    return "m-" + digest[:6]


# ---------------------------------------------------------------- instruction files

def instruction_files(project_dir, max_depth=4):
    """CLAUDE.md files of the project (root, .claude/, nested folders) and .claude/rules/*.md."""
    found = []
    skip = {".git", "node_modules", "vendor", "Pods", "build", "dist", ".venv", "venv", "DerivedData", ".build"}
    root_depth = project_dir.rstrip(os.sep).count(os.sep)
    for current, dirs, files in os.walk(project_dir):
        dirs[:] = [d for d in dirs if d not in skip and not (d.startswith(".") and d != ".claude")]
        if current.count(os.sep) - root_depth >= max_depth:
            dirs[:] = []
        for name in files:
            full = os.path.join(current, name)
            rel = os.path.relpath(full, project_dir)
            if name in ("CLAUDE.md", "CLAUDE.local.md"):
                found.append(rel)
            elif rel.startswith(os.path.join(".claude", "rules")) and name.endswith(".md"):
                found.append(rel)
    return sorted(found)


def instruction_lines(project_dir):
    """(file, line number, text) for every meaningful instruction line."""
    lines = []
    for rel in instruction_files(project_dir):
        try:
            with open(os.path.join(project_dir, rel), encoding="utf-8", errors="replace") as handle:
                in_comment = False
                for number, raw in enumerate(handle, 1):
                    text = raw.strip()
                    if "<!--" in text:
                        in_comment = "-->" not in text
                        continue
                    if in_comment:
                        in_comment = "-->" not in text
                        continue
                    if not text or text.startswith(("#", "```", "<", "---", "|--", "| --")) or not tokens(text):
                        continue
                    lines.append((rel, number, text))
        except OSError:
            continue
    return lines


# ---------------------------------------------------------------- conflicts

def conflicts_for(project_dir, text, scope=None, ignore_ids=()):
    """Active memories and instruction lines about the same thing as `text`."""
    data = load(project_dir)
    found = []
    for memory in data["memories"]:
        if memory["id"] in ignore_ids:
            continue
        score = similarity(text, memory["text"])
        if score >= 0.5:
            found.append({"where": "memory " + memory["id"], "id": memory["id"], "text": memory["text"],
                          "same": normalize(text) == normalize(memory["text"]),
                          "opposite": polarity(text) != polarity(memory["text"]), "score": round(score, 2)})
    for rel, number, line in instruction_lines(project_dir):
        score = similarity(text, line)
        if score >= 0.5:
            found.append({"where": "%s:%d" % (rel, number), "file": rel, "line": number, "text": line,
                          "same": normalize(text) in normalize(line),
                          "opposite": polarity(text) != polarity(line), "score": round(score, 2)})
    found.sort(key=lambda item: -item["score"])
    return found[:6]


# ---------------------------------------------------------------- operations

def add(project_dir, fields, session_id=None):
    """Validate and store a memory. Returns (memory, notes). Raises StoreError for anything unsafe or unclear."""
    text = (fields.get("text") or "").strip()
    why = (fields.get("why") or "").strip()
    if not text:
        raise StoreError("text is required: the rule or fact itself, one line, as an instruction")
    if not why:
        raise StoreError("why is required: the reason behind it, as the person gave it. "
                         "If they gave none, ask them, or write what the reason evidently is and say it is inferred")
    kind = fields.get("kind") or "decision"
    if kind not in KINDS:
        raise StoreError("kind must be one of: " + ", ".join(KINDS))
    if len(text) > 400:
        raise StoreError("text is too long: keep a memory to one or two lines")

    scope = fields.get("scope") or {}
    if not isinstance(scope, dict):
        raise StoreError("scope must be an object with paths, keywords and/or commands")
    clean_scope = {}
    for key in ("paths", "keywords", "commands"):
        values = _clean_list(scope.get(key), "scope." + key)
        if values:
            clean_scope[key] = values
    for pattern in clean_scope.get("commands", []):
        try:
            re.compile(pattern)
        except re.error as error:
            raise StoreError("scope.commands holds an invalid regex %r: %s" % (pattern, error))

    reason = secrets.contains_secret_in_any(
        [text, why, fields.get("quote"), fields.get("said_by"), clean_scope, fields.get("refs"),
         fields.get("until"), fields.get("enforce")], project_dir)
    if reason:
        raise StoreError("not saved: %s. Never store secrets. Describe it without the value, "
                         "for example 'the API key lives in .env as API_KEY'" % reason)

    replaces = _clean_list(fields.get("replaces"), "replaces")
    with locked(project_dir):
        data = load(project_dir)
        by_id = {m["id"]: m for m in data["memories"]}
        for old_id in replaces:
            if old_id not in by_id:
                raise StoreError("replaces: no active memory %s" % old_id)
        for memory in data["memories"]:
            if memory["id"] not in replaces and normalize(memory["text"]) == normalize(text):
                raise StoreError("already stored as %s; nothing added. To change it, pass replaces=[\"%s\"]"
                                 % (memory["id"], memory["id"]))

        memory = {
            "id": _new_id(text),
            "kind": kind,
            "text": text,
            "why": why,
            "said_by": (fields.get("said_by") or gitutil.user_name(project_dir) or "the user").strip(),
            "said_at": now_iso(),
            "source": {"how": (fields.get("source") or "said in a Claude Code session").strip()},
            "scope": clean_scope,
            "applies_to": None,
            "status": "active",
        }
        quote = (fields.get("quote") or "").strip()
        if quote:
            memory["source"]["quote"] = quote[:300]
        written_in = (fields.get("written_in") or "").strip()
        if written_in:
            memory["source"]["written_in"] = written_in
        if fields.get("said_at"):
            memory["said_at"] = fields["said_at"]
        if session_id:
            memory["source"]["session"] = session_id
        until = _validate_until(fields.get("until"), project_dir)
        if until:
            memory["until"] = until
        refs = _clean_list(fields.get("refs"), "refs")
        if refs:
            memory["refs"] = refs
        enforce = _validate_enforce(fields.get("enforce"))
        if enforce:
            memory["enforce"] = enforce
            memory["violations"] = 0
        memory["applies_to"] = (fields.get("applies_to") or "").strip() or _applies_to(memory)

        notes = []
        if replaces:
            archive = load_archive(project_dir)
            for old_id in replaces:
                old = by_id[old_id]
                old.update(status="replaced", replaced_by=memory["id"], replaced_at=now_iso())
                archive["memories"].append(old)
                notes.append("%s is replaced and moved to the archive" % old_id)
                memory.setdefault("replaces", []).append({"id": old_id, "text": old["text"]})
            data["memories"] = [m for m in data["memories"] if m["id"] not in replaces]
            save_archive(project_dir, archive)
        data["memories"].append(memory)
        save(project_dir, data)
    return memory, notes


def _applies_to(memory):
    from . import scope as scope_mod
    text = scope_mod.describe(memory)
    until = memory.get("until")
    if until:
        text += "; until " + describe_until(until)
    return text


def describe_until(until):
    kind, value = until.get("type"), until.get("value")
    if kind == "date":
        return "%s" % value
    if kind == "branch_merged":
        return "branch %s is merged%s" % (value, " into " + until["into"] if until.get("into") else "")
    if kind == "tag":
        return "a new release tag matching %s exists" % value
    if kind == "file_exists":
        return "%s exists" % value
    if kind == "file_missing":
        return "%s is gone" % value
    if kind == "commit":
        return "a commit mentions %r" % value
    return value


def retire(project_dir, memory_id, reason, status="retired"):
    reason = (reason or "").strip()
    if not reason:
        raise StoreError("reason is required: say why this memory no longer applies")
    if secrets.find_secret(reason, project_dir):
        raise StoreError("reason holds a secret; describe it without the value")
    with locked(project_dir):
        data = load(project_dir)
        match = [m for m in data["memories"] if m["id"] == memory_id]
        if not match:
            raise StoreError("no active memory %s" % memory_id)
        memory = match[0]
        memory.update(status=status, retired_at=now_iso(), retired_because=reason)
        archive = load_archive(project_dir)
        archive["memories"].append(memory)
        data["memories"] = [m for m in data["memories"] if m["id"] != memory_id]
        save_archive(project_dir, archive)
        save(project_dir, data)
    return memory


def set_enforce(project_dir, memory_id, enforce):
    enforce = _validate_enforce(enforce)
    with locked(project_dir):
        data = load(project_dir)
        for memory in data["memories"]:
            if memory["id"] == memory_id:
                memory["enforce"] = enforce
                memory.setdefault("violations", 0)
                save(project_dir, data)
                return memory
    raise StoreError("no active memory %s" % memory_id)


def record_violation(project_dir, memory_id):
    """Count a broken rule. Returns the memory after the count; escalates remind -> block."""
    with locked(project_dir):
        data = load(project_dir)
        for memory in data["memories"]:
            if memory["id"] == memory_id:
                memory["violations"] = memory.get("violations", 0) + 1
                memory["last_violation_at"] = now_iso()
                enforce = memory.get("enforce")
                if enforce and enforce["mode"] == "remind" and memory["violations"] >= BLOCK_AFTER_VIOLATIONS:
                    enforce["mode"] = "block"
                    enforce["blocking_since"] = now_iso()
                save(project_dir, data)
                return memory
    return None


def update_memories(project_dir, mutate):
    """Run mutate(data) under the lock and save when it returns True."""
    with locked(project_dir):
        data = load(project_dir)
        if mutate(data):
            save(project_dir, data)
        return data


# ---------------------------------------------------------------- conditions and staleness

def condition_met(project_dir, until, today=None):
    """(met, detail). Only machine-checkable conditions can be met here; manual ones never are."""
    kind, value = until.get("type"), until.get("value", "")
    if kind == "date":
        today = today or datetime.date.today()
        try:
            return today >= datetime.date.fromisoformat(value[:10]), "the date %s has come" % value[:10]
        except ValueError:
            return False, ""
    if kind == "branch_merged":
        return gitutil.is_merged(project_dir, value, until.get("into")), "branch %s was merged" % value
    if kind == "tag":
        before = set(until.get("tags_before") or [])
        new = [tag for tag in gitutil.tags_matching(project_dir, value or "*") if tag not in before]
        return bool(new), "release %s was tagged" % (new[0] if new else value)
    if kind == "file_exists":
        return os.path.exists(os.path.join(project_dir, value)), "%s now exists" % value
    if kind == "file_missing":
        return not os.path.exists(os.path.join(project_dir, value)), "%s is gone" % value
    if kind == "commit":
        args = ["log", "--all", "--fixed-strings", "--grep", value, "--format=%h %s", "-n", "1"]
        if until.get("since"):
            args.insert(1, "--since=" + until["since"])
        out = gitutil.run(project_dir, *args)
        hit = out.strip() if out and out.strip() else None
        return bool(hit), "commit %s mentions %r" % ((hit or "").split(" ")[0], value)
    return False, ""


PATHLIKE = re.compile(r"^[\w@.-]+(/[\w@.*-]+)+/?$|^[\w@-]+\.[A-Za-z0-9]{1,6}$")


def looks_like_path(ref):
    return bool(PATHLIKE.match(ref)) and "://" not in ref


def stale_refs(project_dir, refs, rename_map=None):
    """Refs that no longer exist, each with a suggested replacement when git saw a rename."""
    problems = []
    for ref in refs or []:
        if any(ch in ref for ch in "*?{"):
            continue
        if looks_like_path(ref):
            if os.path.exists(os.path.join(project_dir, ref.rstrip("/"))):
                continue
            if rename_map is None:
                rename_map = gitutil.renames(project_dir)
            moved = rename_map.get(ref.rstrip("/"))
            if not moved:
                prefix = ref.rstrip("/") + "/"
                moved_children = {new.rsplit("/", 1)[0] for old, new in rename_map.items() if old.startswith(prefix)}
                moved = moved_children.pop() if len(moved_children) == 1 else None
            problems.append({"ref": ref, "moved_to": moved})
        elif re.match(r"^[A-Za-z_][A-Za-z0-9_]{3,}$", ref):
            if not gitutil.grep_word(project_dir, ref):
                problems.append({"ref": ref, "moved_to": None})
    return problems
