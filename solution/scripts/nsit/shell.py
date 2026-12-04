"""Shell command parsing for guards: split a command line into simple commands, unwrap sudo/env/bash -c,
normalize flags, and find the files a command writes. Matching on parsed commands closes the easy ways around a
plain regex (`sudo git push -f`, `bash -c "git push --force"`, `git -C repo push --force`)."""
import re
import shlex

SEPARATORS = {";", "&", "&&", "|", "||", "(", ")", "|&", ";;"}
REDIRECTS = {">", ">>", ">|", "&>", "&>>", "1>", "2>", "1>>", "2>>"}
WRAPPERS = {"sudo", "doas", "env", "command", "nohup", "exec", "time", "nice", "builtin", "stdbuf", "timeout",
            "xargs", "caffeinate", "chronic", "ionice", "taskset", "unbuffer"}
# Wrapper options that take a separate value, so the value is not taken for the command name.
VALUE_OPTIONS = {
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "-T", "--user", "--group", "--host", "--prompt",
             "--chdir", "--role", "--type", "--other-user", "--close-from", "--command-timeout"},
    "doas": {"-u", "-C"},
    "env": {"-u", "-C", "--unset", "--chdir"},
    "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "-n", "-p"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "stdbuf": {"-i", "-o", "-e"},
    "xargs": {"-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a", "--arg-file", "--delimiter",
              "--max-args", "--max-procs", "--max-lines", "--replace"},
    "time": {"-f", "-o", "--format", "--output"},
    "taskset": {"-c", "--cpu-list"},
}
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


def _strip_wrappers(words, depth):
    """Drop leading VAR=value words and wrapper programs with their options. Returns (words, nested commands):
    `env -S "..."` hands its string to a nested parse."""
    nested = []
    i = 0
    while i < len(words):
        word = words[i]
        name = word.rsplit("/", 1)[-1]
        if ASSIGNMENT.match(word):
            i += 1
            continue
        if name not in WRAPPERS:
            break
        i += 1
        takes_value = VALUE_OPTIONS.get(name, set())
        while i < len(words) and (words[i].startswith("-") or ASSIGNMENT.match(words[i])):
            option = words[i].split("=", 1)[0]
            if name == "env" and option in ("-S", "--split-string") and i + 1 < len(words):
                nested.extend(simple_commands(" ".join(words[i + 1:]), depth + 1))
                return [], nested
            i += 2 if (option in takes_value and "=" not in words[i]) else 1
        if name == "timeout" and i < len(words) and re.match(r"^\d", words[i]):
            i += 1
    return words[i:], nested


def _shell_script(words):
    """The script of `bash -c '...'`, also with clusters such as -lc, -ec, -xc and with options before it.
    Any later `-c` counts (fail closed); the script is the next word that is not an option or an option value."""
    for index, word in enumerate(words[1:], 1):
        if word.startswith("-") and not word.startswith("--") and "c" in word[1:]:
            skip_next = False
            for later in words[index + 1:]:
                if skip_next:
                    skip_next = False
                    continue
                if later in ("-o", "-O", "+o", "+O", "--rcfile", "--init-file"):
                    skip_next = True
                    continue
                if not later.startswith(("-", "+")):
                    return later
            return ""
    return None


def simple_commands(command, depth=0):
    """Every simple command in the line, as a list of words, with wrappers removed and with `bash -c`, `eval`,
    `env -S`, $(...), backticks and `echo ... | sh` unwrapped into the commands they run."""
    if not command or depth > MAX_DEPTH:
        return []
    found = []
    for match in SUBSTITUTION.finditer(command):
        found.extend(simple_commands(match.group(1) or match.group(2) or "", depth + 1))
    current, previous, separator = [], None, None
    for token in _tokens(command) + [";"]:
        if token not in SEPARATORS:
            current.append(token)
            continue
        words, nested = _strip_wrappers(current, depth)
        found.extend(nested)
        if words:
            name = words[0].rsplit("/", 1)[-1]
            script = _shell_script(words) if name in SHELLS else None
            if script is not None:
                found.extend(simple_commands(script, depth + 1))
            elif name == "eval":
                found.extend(simple_commands(" ".join(words[1:]), depth + 1))
            elif name in SHELLS and separator == "|" and previous and len([w for w in words[1:] if not w.startswith("-")]) == 0:
                # `echo 'git push -f' | sh`: the shell runs what the previous command printed.
                found.extend(simple_commands(" ".join(previous[1:]), depth + 1))
                found.append(words)
            else:
                found.append(words)
        previous, separator, current = words, token, []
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


def _expand_abbreviations(words, long_flags):
    """git and many GNU tools accept a unique prefix of a long option (`--forc` for `--force`)."""
    out = []
    for word in words:
        option = word.split("=", 1)[0]
        if option.startswith("--") and len(option) >= 4:
            full = [flag for flag in long_flags if flag.startswith(option)]
            if len(full) == 1:
                word = full[0] + word[len(option):]
        out.append(word)
    return out


def matches(guarded, command):
    """True when the command runs the guarded command: same program, the guarded words in order, and all of
    the guarded flags (in any order, short or long form, or a long-option prefix)."""
    guard_words, _ = _strip_wrappers(_tokens(guarded), MAX_DEPTH)
    if not guard_words:
        return False
    want_plain, want_flags = _plain(guard_words), _flags(guard_words)
    long_flags = sorted({w.split("=", 1)[0] for w in guard_words if w.startswith("--")} | set(LONG_TO_SHORT))
    if not want_plain:
        return False
    for words in simple_commands(command):
        words = _expand_abbreviations(words, long_flags)
        # Try every position where the program name appears, not only the first word: a wrapper the parser
        # does not know (or misreads) then cannot hide the command. Quoted text stays one word, so
        # `echo 'git push --force'` is not a match.
        for start, word in enumerate(words):
            if word.rsplit("/", 1)[-1] != want_plain[0]:
                continue
            tail = words[start:]
            rest = iter(_plain(tail)[1:])
            if all(any(w == want for w in rest) for want in want_plain[1:]) and want_flags <= _flags(tail):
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
