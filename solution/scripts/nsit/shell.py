"""Shell command parsing for guards: split a command line into simple commands, unwrap sudo/env/bash -c,
normalize flags, and find the files a command writes. Matching on parsed commands closes the easy ways around a
plain regex (`sudo git push -f`, `bash -c "git push --force"`, `git -C repo push --force`)."""
import re
import shlex

SEPARATORS = {";", "&", "&&", "|", "||", "(", ")", "|&", ";;"}
REDIRECTS = {">", ">>", ">|", "&>", "&>>", "1>", "2>", "1>>", "2>>"}
WRAPPERS = {"sudo", "doas", "env", "command", "nohup", "exec", "time", "nice", "builtin", "stdbuf", "timeout"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
LONG_TO_SHORT = {"--force": "-f", "--recursive": "-r", "--delete": "-d", "--hard": "--hard"}
WRITE_COMMANDS = {"cp", "mv", "rm", "touch", "tee", "truncate", "dd", "install", "ln", "chmod", "chown", "mkdir",
                  "rmdir", "rsync", "patch", "unlink", "shred"}
INPLACE_EDITORS = {"sed", "perl", "ruby", "gsed"}
SUBSTITUTION = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
MAX_DEPTH = 3


def _tokens(text):
    lexer = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=";&|()<>")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:  # unbalanced quotes: fall back to a plain split
        return text.replace("\n", " ; ").split()


def _strip_wrappers(words):
    i = 0
    while i < len(words):
        word = words[i]
        name = word.rsplit("/", 1)[-1]
        if ASSIGNMENT.match(word):
            i += 1
        elif name in WRAPPERS:
            i += 1
            while i < len(words) and (words[i].startswith("-") or ASSIGNMENT.match(words[i])):
                i += 1
            if name == "timeout" and i < len(words) and re.match(r"^\d", words[i]):
                i += 1
        else:
            break
    return words[i:]


def simple_commands(command, depth=0):
    """Every simple command in the line, as a list of words, wrappers removed, `bash -c` and $(...) unwrapped."""
    if not command or depth > MAX_DEPTH:
        return []
    found = []
    for match in SUBSTITUTION.finditer(command):
        found.extend(simple_commands(match.group(1) or match.group(2) or "", depth + 1))
    current = []
    for token in _tokens(command) + [";"]:
        if token in SEPARATORS:
            words = _strip_wrappers(current)
            if words:
                name = words[0].rsplit("/", 1)[-1]
                if name in SHELLS and "-c" in words[1:]:
                    index = words.index("-c")
                    if index + 1 < len(words):
                        found.extend(simple_commands(words[index + 1], depth + 1))
                else:
                    found.append(words)
            current = []
        else:
            current.append(token)
    return found


def _flags(words):
    flags = set()
    for word in words:
        if word.startswith("--"):
            flags.add(LONG_TO_SHORT.get(word.split("=", 1)[0], word.split("=", 1)[0]))
        elif word.startswith("-") and len(word) > 1 and not word[1:].isdigit():
            flags.update("-" + char for char in word[1:])
    return flags


def _plain(words):
    return [w for w in words if not w.startswith("-")]


def matches(guarded, command):
    """True when the command runs the guarded command: same program, the guarded words in order, and all of
    the guarded flags (in any order, short or long form)."""
    guard_words = _strip_wrappers(_tokens(guarded))
    if not guard_words:
        return False
    want_plain, want_flags = _plain(guard_words), _flags(guard_words)
    if not want_plain:
        return False
    for words in simple_commands(command):
        plain = _plain(words)
        if not plain or plain[0].rsplit("/", 1)[-1] != want_plain[0]:
            continue
        rest = iter(plain[1:])
        if all(any(word == want for word in rest) for want in want_plain[1:]) and want_flags <= _flags(words):
            return True
    return False


def segments_text(command):
    return [" ".join(words) for words in simple_commands(command)]


def written_paths(command):
    """Files the command may write: redirect targets, arguments of file-changing commands, in-place edits."""
    paths = []
    for words in simple_commands(command):
        name = words[0].rsplit("/", 1)[-1]
        for i, word in enumerate(words):
            if word in REDIRECTS and i + 1 < len(words):
                paths.append(words[i + 1])
        if name in WRITE_COMMANDS or (name in INPLACE_EDITORS and any(w.startswith("-i") or w == "-pi" for w in words)):
            for word in words[1:]:
                if word in REDIRECTS or word.startswith("-"):
                    continue
                paths.append(word[3:] if word.startswith("of=") else word)
        if name == "git" and len(words) > 1 and words[1] in ("checkout", "restore", "rm", "mv", "apply"):
            paths.extend(w for w in words[2:] if not w.startswith("-"))
    return [p for p in paths if p and p not in REDIRECTS and p not in SEPARATORS]
