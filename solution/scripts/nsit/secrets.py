"""Secret detection and redaction. Nothing the plugin keeps between sessions may hold a secret."""
import os
import re

SECRET_PATTERNS = [
    re.compile(r"sk-(ant-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"(ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{30,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"npm_[A-Za-z0-9]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@"),
    re.compile(r"[Bb]earer\s+[A-Za-z0-9._~+/-]{20,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"(sk|pk|rk)_(live|test)_[A-Za-z0-9]{16,}"),
    re.compile(r"glpat-[A-Za-z0-9_-]{20,}"),
]

# NAME=value or NAME: value where NAME looks sensitive and the value is not a placeholder.
ASSIGNMENT = re.compile(
    r"(?i)\b([A-Z0-9_]*(SECRET|TOKEN|PASSWORD|PASSWD|PWD|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIALS?|AUTH)[A-Z0-9_]*)"
    r"\s*[=:]\s*['\"]?([^\s'\"`]{6,})"
)
PLACEHOLDER = re.compile(r"(?i)^(\$\{?[A-Z_]+\}?|<[^>]+>|x{3,}|\*{3,}|\.{3,}|changeme|your[_-].*|example.*|placeholder|redacted|\[removed\]|\[secret\]|null|none|true|false)$")

ENV_FILE = re.compile(r"^\.env(\..+)?$")
ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
SAFE_ENV_SUFFIXES = (".example", ".sample", ".template")

_env_cache = {}


def env_values(project_dir):
    """Values defined in the project's .env files (not examples). Cached per directory."""
    if project_dir in _env_cache:
        return _env_cache[project_dir]
    values = set()
    try:
        names = os.listdir(project_dir)
    except OSError:
        names = []
    for name in names:
        if not ENV_FILE.match(name) or name.endswith(SAFE_ENV_SUFFIXES):
            continue
        try:
            with open(os.path.join(project_dir, name), encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    match = ENV_LINE.match(line)
                    if not match:
                        continue
                    value = match.group(2).strip().strip("'\"")
                    if len(value) >= 6 and not PLACEHOLDER.match(value):
                        values.add(value)
        except OSError:
            continue
    _env_cache[project_dir] = values
    return values


def find_secret(text, project_dir=None):
    """Return a short reason if the text holds a secret, else None. Never returns the secret itself."""
    if not text:
        return None
    for pattern in SECRET_PATTERNS:
        if pattern.search(text):
            return "it looks like a key or token"
    for match in ASSIGNMENT.finditer(text):
        if not PLACEHOLDER.match(match.group(3)):
            return "it assigns a value to %s" % match.group(1)
    if project_dir:
        for value in env_values(project_dir):
            if value in text:
                return "it holds a value from the project's .env file"
    return None


def redact(text, project_dir=None):
    """Replace every secret-looking part of the text with [secret]."""
    if not text:
        return text
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("[secret]", text)
    text = ASSIGNMENT.sub(lambda m: m.group(0) if PLACEHOLDER.match(m.group(3)) else m.group(0).replace(m.group(3), "[secret]"), text)
    if project_dir:
        for value in sorted(env_values(project_dir), key=len, reverse=True):
            text = text.replace(value, "[secret]")
    return text


def contains_secret_in_any(values, project_dir=None):
    for value in values:
        if isinstance(value, str):
            reason = find_secret(value, project_dir)
            if reason:
                return reason
        elif isinstance(value, (list, tuple)):
            reason = contains_secret_in_any(value, project_dir)
            if reason:
                return reason
        elif isinstance(value, dict):
            reason = contains_secret_in_any(list(value.values()), project_dir)
            if reason:
                return reason
    return None
