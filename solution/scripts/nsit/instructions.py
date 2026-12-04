"""Checks on the project's instruction files (CLAUDE.md and .claude/rules): stale paths and commands,
duplicates, contradictions, length, and written prohibitions that can be enforced."""
import json
import os
import re

from . import gitutil, store

MAX_LINES = 150
BACKTICK = re.compile(r"`([^`\n]+)`")
PKG_RUN = re.compile(r"^(npm|pnpm|yarn|bun)\s+(?:run\s+)?([\w:.-]+)")
MAKE_RUN = re.compile(r"^make\s+([\w.-]+)")
PKG_BUILTINS = {"install", "i", "ci", "add", "remove", "rm", "uninstall", "update", "up", "init", "create", "exec",
                "dlx", "x", "publish", "link", "version", "outdated", "audit", "why", "list", "ls", "login",
                "logout", "pack", "prune", "rebuild", "config", "help", "start", "test", "t", "run"}
# "Never run `git push --force`." / "Don't use `npm install`, use `pnpm install`". The command must end the clause,
# so "Don't run `npm test` in watch mode" (a narrower rule) is not turned into a block on every `npm test`.
PROHIBITION = re.compile(
    r"(?i)\b(never|don't|do not|must not|mustn't)\s+(?:ever\s+)?(?:run|use|call|execute|invoke|type)?\s*"
    r"`([^`\n]{2,80})`\s*(?=$|[.,;:!)]|\s+(?:-|—|–|instead|again|directly|yourself|here)(?:\s|$|[.,;:!]))")


def _package_scripts(project_dir):
    scripts = set()
    for current, dirs, files in os.walk(project_dir):
        dirs[:] = [d for d in dirs if d not in ("node_modules", ".git", "dist", "build")]
        if current.count(os.sep) - project_dir.count(os.sep) > 2:
            dirs[:] = []
        if "package.json" in files:
            try:
                with open(os.path.join(current, "package.json"), encoding="utf-8") as handle:
                    scripts.update((json.load(handle).get("scripts") or {}).keys())
            except (OSError, ValueError, AttributeError):
                continue
    return scripts


def _make_targets(project_dir):
    targets = set()
    for name in ("Makefile", "makefile", "GNUmakefile"):
        try:
            with open(os.path.join(project_dir, name), encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    match = re.match(r"^([A-Za-z0-9_.-]+)\s*:(?!=)", line)
                    if match:
                        targets.add(match.group(1))
        except OSError:
            continue
    return targets


def stale_lines(project_dir):
    """Instruction lines that name a path, package script or make target that no longer exists."""
    has_package = os.path.exists(os.path.join(project_dir, "package.json"))
    has_make = any(os.path.exists(os.path.join(project_dir, n)) for n in ("Makefile", "makefile", "GNUmakefile"))
    scripts = _package_scripts(project_dir) if has_package else set()
    targets = _make_targets(project_dir) if has_make else set()
    rename_map = None
    findings = []
    for rel, number, text in store.instruction_lines(project_dir):
        base = os.path.dirname(rel) if not rel.startswith(".claude") else ""
        for token in BACKTICK.findall(text):
            token = token.strip()
            match = PKG_RUN.match(token)
            if match and has_package:
                script = match.group(2)
                if script not in scripts and script not in PKG_BUILTINS:
                    findings.append({"where": "%s:%d" % (rel, number), "text": text,
                                     "problem": "`%s` names package script %r, which package.json no longer has"
                                                % (token, script),
                                     "hint": ("scripts now: " + ", ".join(sorted(scripts)[:12])) if scripts else ""})
                continue
            match = MAKE_RUN.match(token)
            if match and has_make:
                if match.group(1) not in targets:
                    findings.append({"where": "%s:%d" % (rel, number), "text": text,
                                     "problem": "`%s` names make target %r, which the Makefile no longer has"
                                                % (token, match.group(1)),
                                     "hint": "targets now: " + ", ".join(sorted(targets)[:12])})
                continue
            if " " in token or not store.looks_like_path(token) or any(c in token for c in "*?{$<"):
                continue
            candidates = [os.path.join(project_dir, token), os.path.join(project_dir, base, token)]
            if any(os.path.exists(c.rstrip("/")) for c in candidates):
                continue
            if "/" not in token.rstrip("/"):
                # A bare file name may live in any folder: stale only if git tracks it nowhere.
                tracked = gitutil.run(project_dir, "ls-files", "--", "*/" + token, token)
                if tracked is None or tracked.strip():
                    continue
            if rename_map is None:
                rename_map = gitutil.renames(project_dir)
            moved = rename_map.get(token.rstrip("/"))
            findings.append({"where": "%s:%d" % (rel, number), "text": text,
                             "problem": "`%s` does not exist any more" % token,
                             "hint": ("git shows it moved to `%s`" % moved) if moved else ""})
    return findings


def duplicates_and_contradictions(project_dir):
    lines = store.instruction_lines(project_dir)
    findings = []
    seen = {}
    for rel, number, text in lines:
        key = store.normalize(text)
        if key in seen:
            findings.append({"where": "%s:%d" % (rel, number), "text": text,
                             "problem": "duplicate of %s" % seen[key]})
        else:
            seen[key] = "%s:%d" % (rel, number)
    for i in range(len(lines)):
        for j in range(i + 1, len(lines)):
            a, b = lines[i], lines[j]
            if store.normalize(a[2]) == store.normalize(b[2]):
                continue
            if store.polarity(a[2]) != store.polarity(b[2]) and store.similarity(a[2], b[2]) >= 0.6:
                findings.append({"where": "%s:%d and %s:%d" % (a[0], a[1], b[0], b[1]),
                                 "text": "%s  <->  %s" % (a[2], b[2]),
                                 "problem": "these two lines may contradict each other"})
    return findings[:10]


def long_files(project_dir):
    findings = []
    for rel in store.instruction_files(project_dir):
        try:
            with open(os.path.join(project_dir, rel), encoding="utf-8", errors="replace") as handle:
                count = sum(1 for _ in handle)
        except OSError:
            continue
        if count > MAX_LINES:
            findings.append({"where": rel, "text": "", "problem": "%d lines; keep it under %d" % (count, MAX_LINES)})
    return findings


def lint(project_dir):
    return stale_lines(project_dir) + duplicates_and_contradictions(project_dir) + long_files(project_dir)


def written_prohibitions(project_dir):
    """Lines like "Never run `git push --force`": (where, line text, command) for commands that can be guarded."""
    found = []
    for rel, number, text in store.instruction_lines(project_dir):
        for match in PROHIBITION.finditer(text):
            command = match.group(2).strip()
            if re.match(r"^[\w./-]+(\s|$)", command) and not store.looks_like_path(command):
                found.append(("%s:%d" % (rel, number), text, command))
    return found


def command_pattern(command):
    """A regex that matches the command when it starts a shell segment, with flexible spacing."""
    parts = [re.escape(p) for p in command.split()]
    return r"(^|[;&|(]\s*|\bsudo\s+)" + r"\s+".join(parts) + r"(\s|$|[;&|)])"
