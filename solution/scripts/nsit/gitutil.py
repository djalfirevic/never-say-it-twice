"""Small, read-only git helpers. Every call fails soft: no git, no repo, or a slow repo gives an empty answer."""
import re
import subprocess

TIMEOUT_SECONDS = 4
# Branch, ref and tag-glob values come from memory.json, which is committed and so untrusted: a value that git
# could read as an option (leading "-") or that holds odd characters is refused before it reaches the command line.
SAFE_REF = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./@*?\[\]{}^~+-]{0,200}$")


def safe_ref(value):
    return bool(value) and SAFE_REF.match(value) is not None and ".." not in value


def run(project_dir, *args):
    try:
        result = subprocess.run(
            ["git", "-C", project_dir] + list(args),
            capture_output=True, text=True, timeout=TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def toplevel(directory):
    out = run(directory, "rev-parse", "--show-toplevel")
    return out.strip() if out else None


def user_name(project_dir):
    out = run(project_dir, "config", "user.name")
    return out.strip() if out and out.strip() else None


def default_branch(project_dir):
    out = run(project_dir, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if out and out.strip():
        return out.strip()
    for name in ("main", "master", "trunk", "develop"):
        if run(project_dir, "rev-parse", "--verify", "--quiet", "refs/heads/" + name) is not None:
            return name
    return "HEAD"


def branch_exists(project_dir, branch):
    if not safe_ref(branch):
        return None
    for ref in ("refs/heads/" + branch, "refs/remotes/origin/" + branch):
        if run(project_dir, "rev-parse", "--verify", "--quiet", ref) is not None:
            return ref
    return None


def is_merged(project_dir, branch, into=None):
    """True when the branch's commits are in `into`, or a merge commit into `into` names the branch."""
    if not safe_ref(branch) or (into and not safe_ref(into)):
        return False
    target = into or default_branch(project_dir)
    if not safe_ref(target):
        return False
    ref = branch_exists(project_dir, branch)
    if ref and ref.split("/")[-1] != target.split("/")[-1]:
        if run(project_dir, "merge-base", "--is-ancestor", ref, target) is not None:
            return True
    out = run(project_dir, "log", target, "--merges", "--fixed-strings", "--grep", branch, "--format=%h", "-n", "1")
    if out and out.strip():
        return True
    # Squash merges: GitHub puts the branch or PR title in the subject; look for the branch name.
    out = run(project_dir, "log", target, "--fixed-strings", "--grep", branch, "--format=%h", "-n", "1")
    return bool(out and out.strip() and ref is None)


def tags_matching(project_dir, pattern):
    if not safe_ref(pattern):
        return []
    out = run(project_dir, "tag", "--list", pattern)
    return [line for line in (out or "").splitlines() if line.strip()]


def commit_matching(project_dir, text):
    out = run(project_dir, "log", "--all", "--fixed-strings", "--grep", text, "--format=%h %s", "-n", "1")
    return out.strip() if out and out.strip() else None


def renames(project_dir, limit=400):
    """Map old path -> newest path, from recent history."""
    out = run(project_dir, "log", "-M", "--diff-filter=R", "--name-status", "--format=", "-n", str(limit))
    mapping = {}
    for line in reversed((out or "").splitlines()):
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].startswith("R"):
            old, new = parts[1], parts[2]
            mapping[old] = new
            for key, value in list(mapping.items()):
                if value == old:
                    mapping[key] = new
    return mapping


def is_tracked_or_exists(project_dir, path):
    out = run(project_dir, "ls-files", "--error-unmatch", "--", path)
    return out is not None


def blame_line(project_dir, rel_path, line):
    """(author, ISO time) of a line, or (None, None)."""
    out = run(project_dir, "blame", "--porcelain", "-L", "%d,%d" % (line, line), "--", rel_path)
    author, when = None, None
    for row in (out or "").splitlines():
        if row.startswith("author "):
            author = row[len("author "):].strip()
        elif row.startswith("author-time "):
            import datetime
            stamp = int(row.split()[1])
            when = datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).replace(microsecond=0)
            when = when.isoformat().replace("+00:00", "Z")
    if author == "Not Committed Yet":
        author, when = None, None
    return author, when


def grep_word(project_dir, word):
    out = run(project_dir, "grep", "-l", "--fixed-strings", "-w", "-e", word, "--", ".")
    return bool(out and out.strip())
