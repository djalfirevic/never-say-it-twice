"""Per-session scratch state and the local failure counter. Git-ignored. Commands are stored redacted."""
import os
import re
import time

from . import secrets, store

KEEP_SECONDS = 3 * 24 * 3600


def _safe_id(session_id):
    return re.sub(r"[^A-Za-z0-9_-]", "_", session_id or "unknown")[:80]


def _path(project_dir, session_id):
    return os.path.join(store.store_dir(project_dir), "state", "session-%s.json" % _safe_id(session_id))


def load(project_dir, session_id):
    data = store._read_json(_path(project_dir, session_id), {})
    data.setdefault("injected", [])
    data.setdefault("failures", [])
    return data


def save(project_dir, session_id, data):
    store._ensure_dir(project_dir)
    store.write_json(_path(project_dir, session_id), data)


def cleanup(project_dir):
    directory = os.path.join(store.store_dir(project_dir), "state")
    cutoff = time.time() - KEEP_SECONDS
    try:
        for name in os.listdir(directory):
            if name.startswith("session-"):
                full = os.path.join(directory, name)
                if os.path.getmtime(full) < cutoff:
                    os.unlink(full)
    except OSError:
        pass


def _failures_path(project_dir):
    return os.path.join(store.store_dir(project_dir), "state", "failures.json")


def normalize_command(command):
    return re.sub(r"\s+", " ", (command or "").strip())[:300]


def record_failure(project_dir, command):
    """Count a failed command across sessions. Returns its count."""
    cmd = secrets.redact(normalize_command(command), project_dir)
    with store.locked(project_dir):
        data = store._read_json(_failures_path(project_dir), {"commands": []})
        for entry in data["commands"]:
            if entry["command"] == cmd:
                entry["count"] += 1
                entry["last_at"] = store.now_iso()
                count = entry["count"]
                break
        else:
            data["commands"].append({"command": cmd, "count": 1, "last_at": store.now_iso()})
            count = 1
        data["commands"] = sorted(data["commands"], key=lambda e: e["last_at"], reverse=True)[:50]
        store.write_json(_failures_path(project_dir), data)
    return count


def failure_count(project_dir, command):
    cmd = secrets.redact(normalize_command(command), project_dir)
    data = store._read_json(_failures_path(project_dir), {"commands": []})
    for entry in data["commands"]:
        if entry["command"] == cmd:
            return entry["count"]
    return 0


def command_parts(command):
    """The pieces of a command line, without redirections, so `x 2>&1 | tail` and `x` share the part `x`."""
    text = re.sub(r"\d*(?:&>>?|>>?&?|<)\s*\S+", " ", command or "")
    return {normalize_command(part) for part in re.split(r"\|\||&&|\|&|[|;&\n]", text) if part.strip()}


def failed_before(project_dir, command):
    """True when a part of this command is a part of a command that failed in this project."""
    parts = command_parts(secrets.redact(command or "", project_dir))
    data = store._read_json(_failures_path(project_dir), {"commands": []})
    return any(parts & command_parts(entry["command"]) for entry in data["commands"])


def clear_failure(project_dir, command):
    cmd = secrets.redact(normalize_command(command), project_dir)
    with store.locked(project_dir):
        data = store._read_json(_failures_path(project_dir), {"commands": []})
        data["commands"] = [e for e in data["commands"] if e["command"] != cmd]
        store.write_json(_failures_path(project_dir), data)
