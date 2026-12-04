"""Where a memory applies: path globs, prompt keywords, and command patterns."""
import os
import re

_glob_cache = {}


def _expand_braces(pattern):
    match = re.search(r"\{([^{}]*)\}", pattern)
    if not match:
        return [pattern]
    head, tail = pattern[:match.start()], pattern[match.end():]
    results = []
    for option in match.group(1).split(","):
        results.extend(_expand_braces(head + option + tail))
    return results


def _glob_to_regex(pattern):
    out = []
    i = 0
    while i < len(pattern):
        char = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif char == "*":
            out.append("[^/]*")
            i += 1
        elif char == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(char))
            i += 1
    return "".join(out)


def glob_matches(pattern, rel_path):
    """Match a project-relative path against a glob. A pattern without a slash matches any folder depth;
    a pattern naming a folder matches everything inside it."""
    pattern = pattern.strip()
    if pattern.startswith("./"):
        pattern = pattern[2:]
    pattern = pattern.lstrip("/")
    if not pattern:
        return False
    key = pattern
    if key not in _glob_cache:
        regexes = []
        for variant in _expand_braces(pattern):
            body = _glob_to_regex(variant.rstrip("/"))
            if "/" not in variant.rstrip("/"):
                body = "(?:.*/)?" + body
            regexes.append(re.compile("^" + body + "(?:/.*)?$"))
        _glob_cache[key] = regexes
    return any(regex.match(rel_path) for regex in _glob_cache[key])


def relative(project_dir, path):
    if not path:
        return None
    absolute = path if os.path.isabs(path) else os.path.join(project_dir, path)
    try:
        rel = os.path.relpath(os.path.realpath(absolute), os.path.realpath(project_dir))
    except ValueError:
        return None
    if rel.startswith(".."):
        return None
    return rel.replace(os.sep, "/")


def path_applies(memory, rel_path):
    paths = (memory.get("scope") or {}).get("paths") or []
    return bool(rel_path) and any(glob_matches(pattern, rel_path) for pattern in paths)


def keyword_applies(memory, text):
    keywords = (memory.get("scope") or {}).get("keywords") or []
    lowered = (text or "").lower()
    for keyword in keywords:
        word = keyword.strip().lower()
        if word and re.search(r"(?<![A-Za-z0-9])" + re.escape(word) + r"(?![A-Za-z0-9])", lowered):
            return True
    return False


def command_applies(memory, command):
    patterns = (memory.get("scope") or {}).get("commands") or []
    return any(safe_search(pattern, command) for pattern in patterns)


def safe_search(pattern, text):
    if not pattern or text is None:
        return False
    try:
        return re.search(pattern, text) is not None
    except re.error:
        return pattern in text


def is_global(memory):
    scope = memory.get("scope") or {}
    return not (scope.get("paths") or scope.get("keywords") or scope.get("commands"))


def describe(memory):
    scope = memory.get("scope") or {}
    parts = []
    if scope.get("paths"):
        parts.append("files " + ", ".join(scope["paths"]))
    if scope.get("keywords"):
        parts.append("tasks about " + ", ".join(scope["keywords"]))
    if scope.get("commands"):
        parts.append("commands matching " + ", ".join(scope["commands"]))
    return "; ".join(parts) if parts else "whole project"


BASH_PATH_TOKEN = re.compile(r"[\w./@-]+")


def paths_in_command(project_dir, command):
    """Project-relative paths a shell command mentions, for path-scoped rules on Bash."""
    found = []
    for token in BASH_PATH_TOKEN.findall(command or ""):
        if "/" not in token and "." not in token:
            continue
        rel = relative(project_dir, token)
        if rel and rel != "." and os.path.exists(os.path.join(project_dir, rel)):
            found.append(rel)
    return found
