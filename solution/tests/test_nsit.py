"""Tests for never-say-it-twice. Run: python3 -m unittest discover -s solution/tests -v"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

from nsit import instructions, scope, secrets, shell, state, store  # noqa: E402

# Fake credentials, built from parts so the repo's own secret scan does not flag this file.
FAKE_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
FAKE_BEARER_VALUE = "abcdefghij" + "klmnopqrstuvwxyz123"
FAKE_BEARER = "Bear" + "er " + FAKE_BEARER_VALUE


def git(root, *args):
    subprocess.run(["git", "-C", root] + list(args), check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="Ana", GIT_AUTHOR_EMAIL="ana@example.invalid",
                            GIT_COMMITTER_NAME="Ana", GIT_COMMITTER_EMAIL="ana@example.invalid"))


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="nsit-test-"))
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.name", "Ana")
        write(self.root, "README.md", "demo\n")
        write(self.root, "src/payments/charge.py", "def charge():\n    pass\n")
        write(self.root, "package.json", json.dumps({"scripts": {"test": "jest", "lint": "eslint ."}}))
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        secrets._env_cache.clear()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def add(self, **fields):
        fields.setdefault("why", "the team agreed")
        fields.setdefault("kind", "decision")
        return store.add(self.root, fields)[0]


class SecretsTest(RepoTest):
    def test_detects_tokens_assignments_and_env_values(self):
        write(self.root, ".env", "API_KEY=s3cr3t-value-123\nEMPTY=\n")
        self.assertIsNotNone(secrets.find_secret("use " + FAKE_TOKEN, self.root))
        self.assertIsNotNone(secrets.find_secret("PASSWORD=hunter22", self.root))
        self.assertIsNotNone(secrets.find_secret("the key is s3cr3t-value-123", self.root))
        self.assertIsNone(secrets.find_secret("API_KEY=${API_KEY} comes from .env", self.root))
        self.assertIsNone(secrets.find_secret("use pnpm, not npm", self.root))

    def test_redact_removes_secret(self):
        write(self.root, ".env", "TOKEN=abcdef123456\n")
        out = secrets.redact("curl -H 'X: abcdef123456' " + FAKE_TOKEN, self.root)
        self.assertNotIn("abcdef123456", out)
        self.assertNotIn(FAKE_TOKEN, out)

    def test_store_refuses_secret(self):
        with self.assertRaises(store.StoreError):
            self.add(text="Deploy with token " + FAKE_TOKEN)
        self.assertEqual(store.load(self.root)["memories"], [])


class StoreTest(RepoTest):
    def test_add_keeps_who_when_why_and_where(self):
        memory = self.add(text="Use pnpm, not npm", why="lockfile is pnpm", quote="we use pnpm here",
                          scope={"paths": ["src/payments/**"]})
        self.assertEqual(memory["said_by"], "Ana")
        self.assertTrue(memory["said_at"].endswith("Z"))
        self.assertEqual(memory["why"], "lockfile is pnpm")
        self.assertIn("src/payments/**", memory["applies_to"])
        self.assertEqual(memory["source"]["quote"], "we use pnpm here")

    def test_requires_why(self):
        with self.assertRaises(store.StoreError):
            store.add(self.root, {"text": "Use pnpm", "kind": "rule"})

    def test_duplicate_is_refused_and_replace_archives(self):
        first = self.add(text="Use npm for scripts")
        with self.assertRaises(store.StoreError):
            self.add(text="Use npm for scripts.")
        second = self.add(text="Use pnpm for scripts", replaces=[first["id"]])
        active = store.load(self.root)["memories"]
        self.assertEqual([m["id"] for m in active], [second["id"]])
        archived = store.load_archive(self.root)["memories"]
        self.assertEqual(archived[0]["replaced_by"], second["id"])

    def test_conflicts_include_claude_md_line(self):
        write(self.root, "CLAUDE.md", "# Rules\n\n- Use npm to install packages and run scripts\n")
        found = store.conflicts_for(self.root, "Never use npm to install packages; use pnpm")
        self.assertTrue(any(f["where"] == "CLAUDE.md:3" for f in found))

    def test_retire_moves_to_archive_with_reason(self):
        memory = self.add(text="Leave the checkout page alone")
        store.retire(self.root, memory["id"], "redesign merged")
        self.assertEqual(store.load(self.root)["memories"], [])
        self.assertEqual(store.load_archive(self.root)["memories"][0]["retired_because"], "redesign merged")

    def test_violation_escalates_to_block(self):
        memory = self.add(text="Never run deploy by hand", enforce={"tool": "Bash", "pattern": "deploy", "mode": "remind"})
        updated = store.record_violation(self.root, memory["id"])
        self.assertEqual(updated["enforce"]["mode"], "block")
        self.assertEqual(updated["violations"], 1)


class ConditionTest(RepoTest):
    def test_date(self):
        past = {"type": "date", "value": "2000-01-01"}
        future = {"type": "date", "value": "2999-01-01"}
        self.assertTrue(store.condition_met(self.root, past)[0])
        self.assertFalse(store.condition_met(self.root, future)[0])

    def test_branch_merged(self):
        git(self.root, "checkout", "-q", "-b", "redesign")
        write(self.root, "src/new.py", "x = 1\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "redesign work")
        git(self.root, "checkout", "-q", "main")
        until = {"type": "branch_merged", "value": "redesign"}
        self.assertFalse(store.condition_met(self.root, until)[0])
        git(self.root, "merge", "-q", "--no-ff", "-m", "Merge branch 'redesign'", "redesign")
        self.assertTrue(store.condition_met(self.root, until)[0])

    def test_option_like_refs_never_reach_git(self):
        with self.assertRaises(store.StoreError):
            self.add(text="Freeze checkout", until={"type": "branch_merged", "value": "--output=/tmp/x"})
        with self.assertRaises(store.StoreError):
            self.add(text="Freeze checkout", until={"type": "branch_merged", "value": "redesign", "into": "-o x"})
        planted = {"type": "branch_merged", "value": "redesign", "into": "--output=" + self.root + "/pwned"}
        self.assertFalse(store.condition_met(self.root, planted)[0])
        self.assertFalse(os.path.exists(os.path.join(self.root, "pwned")))
        self.assertFalse(store.condition_met(self.root, {"type": "tag", "value": "--sort=x"})[0])

    def test_tag_only_counts_new_release(self):
        git(self.root, "tag", "v1.0.0")
        memory = self.add(text="Freeze the public API", until={"type": "tag", "value": "v*"})
        self.assertEqual(memory["until"]["tags_before"], ["v1.0.0"])
        self.assertFalse(store.condition_met(self.root, memory["until"])[0])
        git(self.root, "tag", "v2.0.0")
        self.assertTrue(store.condition_met(self.root, memory["until"])[0])

    def test_stale_ref_follows_rename(self):
        os.makedirs(os.path.join(self.root, "src/billing"), exist_ok=True)
        git(self.root, "mv", "src/payments/charge.py", "src/billing/charge.py")
        git(self.root, "commit", "-q", "-m", "move")
        problems = store.stale_refs(self.root, ["src/payments/charge.py", "README.md"])
        self.assertEqual(problems, [{"ref": "src/payments/charge.py", "moved_to": "src/billing/charge.py"}])

    def test_file_without_extension_is_not_stale(self):
        write(self.root, "Makefile", "test:\n\tjest\n")
        self.assertEqual(store.stale_refs(self.root, ["Makefile", "Dockerfile"]),
                         [{"ref": "Dockerfile", "moved_to": None}])


class ScopeTest(unittest.TestCase):
    def test_globs(self):
        self.assertTrue(scope.glob_matches("src/payments/**", "src/payments/a/b.py"))
        self.assertTrue(scope.glob_matches("src/payments", "src/payments/b.py"))
        self.assertTrue(scope.glob_matches("*.sql", "db/migrations/001.sql"))
        self.assertTrue(scope.glob_matches("src/**/*.{ts,tsx}", "src/ui/App.tsx"))
        self.assertFalse(scope.glob_matches("src/payments/**", "src/billing/b.py"))
        self.assertFalse(scope.glob_matches("*.sql", "db/schema.py"))

    def test_keywords_are_whole_words(self):
        memory = {"scope": {"keywords": ["release"]}}
        self.assertTrue(scope.keyword_applies(memory, "Prepare the release notes"))
        self.assertFalse(scope.keyword_applies(memory, "fix the released flag"))


class ShellTest(unittest.TestCase):
    def test_guard_survives_wrappers_flags_and_subshells(self):
        for command in ["git push --force", "sudo git push -f origin main", "git -C repo push origin --force",
                        "cd x && bash -c 'git push --force'", "FOO=1 env git push -f", "echo $(git push -f)",
                        "git status\ngit push --force"]:
            self.assertTrue(shell.matches("git push --force", command), command)
        for command in ["git push origin main", "git push --force-with-lease", "echo 'git push --force'",
                        "git pull --force"]:
            self.assertFalse(shell.matches("git push --force", command), command)

    def test_wrapper_values_shell_clusters_eval_and_pipes(self):
        for command in ["sudo -u root git push --force", "nice -n 5 git push -f", "timeout -s KILL 30 git push -f",
                        "bash -lc 'git push --force'", "sh -ec \"git push -f\"", "eval git push --force",
                        "echo 'git push --force' | sh", "env -S 'git push -f'", "xargs -I{} git push --force",
                        "git push --forc", "git push --for origin", "bash -o posix -c 'git push -f'",
                        "bash +x -c 'git push -f'", "xargs -i git push --force", "xargs -l git push -f",
                        "frobnicate --wrap git push --force", "bash -oc posix 'git push -f'",
                        "bash -Oc extglob 'git push --force'"]:
            self.assertTrue(shell.matches("git push --force", command), command)
        self.assertFalse(shell.matches("git push --force", "echo 'git push --force' > notes.txt"))

    def test_combined_short_flags(self):
        self.assertTrue(shell.matches("rm -rf build", "rm -fr build"))
        self.assertTrue(shell.matches("rm -rf build", "rm --recursive --force build"))
        self.assertFalse(shell.matches("rm -rf build", "rm -r build"))

    def test_written_paths(self):
        self.assertIn("src/generated/api.ts", shell.written_paths("echo x > src/generated/api.ts"))
        self.assertIn("src/generated/api.ts", shell.written_paths("sed -i '' s/a/b/ src/generated/api.ts"))
        self.assertIn("src/generated/a.ts", shell.written_paths("cp /tmp/a.ts src/generated/a.ts"))
        self.assertEqual(shell.written_paths("cat src/generated/api.ts"), [])


class InstructionsTest(RepoTest):
    def test_stale_script_duplicate_and_contradiction(self):
        write(self.root, "CLAUDE.md", "# Notes\n\n- Run `npm run build:prod` before pushing\n"
                                      "- Always use tabs for indentation in Python files\n"
                                      "- Always use tabs for indentation in Python files\n"
                                      "- Never use tabs for indentation in Python files\n")
        problems = " | ".join(f["problem"] for f in instructions.lint(self.root))
        self.assertIn("build:prod", problems)
        self.assertIn("duplicate", problems)
        self.assertIn("contradict", problems)

    def test_missing_path_with_rename_hint(self):
        os.makedirs(os.path.join(self.root, "src/billing"), exist_ok=True)
        git(self.root, "mv", "src/payments/charge.py", "src/billing/charge.py")
        git(self.root, "commit", "-q", "-m", "move")
        write(self.root, "CLAUDE.md", "- Payment logic lives in `src/payments/charge.py`\n")
        findings = instructions.stale_lines(self.root)
        self.assertEqual(len(findings), 1)
        self.assertIn("src/billing/charge.py", findings[0]["hint"])

    def test_prohibitions_are_strict(self):
        write(self.root, "CLAUDE.md", "- Never run `git push --force`.\n"
                                      "- Don't use `npm install`, use `pnpm install`\n"
                                      "- Don't run `npm test` in watch mode\n")
        commands = [c for _, _, c in instructions.written_prohibitions(self.root)]
        self.assertEqual(commands, ["git push --force", "npm install"])
        import re
        pattern = instructions.command_pattern("git push --force")
        self.assertTrue(re.search(pattern, "cd x && git push  --force origin main"))
        self.assertFalse(re.search(pattern, "git push origin main"))


class HookTest(RepoTest):
    def run_hook(self, event, payload):
        payload = dict({"session_id": "s1", "cwd": self.root, "hook_event_name": event}, **payload)
        result = subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook.py"), event],
                                input=json.dumps(payload), capture_output=True, text=True, timeout=30,
                                env=dict(os.environ, CLAUDE_PROJECT_DIR=self.root))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout) if result.stdout.strip() else {}

    def context(self, out):
        return (out.get("hookSpecificOutput") or {}).get("additionalContext", "")

    def test_session_start_shows_global_hides_scoped_and_retires_expired(self):
        self.add(text="Write commit messages in English", why="the team is international")
        self.add(text="Use Decimal for money", why="float rounding lost cents", scope={"paths": ["src/payments/**"]})
        self.add(text="Leave the login page alone", why="redesign in flight",
                 until={"type": "date", "value": "2000-01-01"})
        out = self.run_hook("SessionStart", {"source": "startup"})
        text = self.context(out)
        self.assertIn("Write commit messages in English", text)
        self.assertNotIn("Use Decimal for money", text)
        self.assertIn("Retired since last time", text)
        self.assertIn("Leave the login page alone", text)
        self.assertIn("retired 1 rule", out.get("systemMessage", ""))

    def test_path_scoped_rule_arrives_once_on_matching_file(self):
        self.add(text="Use Decimal for money", why="float rounding lost cents", scope={"paths": ["src/payments/**"]})
        out = self.run_hook("PreToolUse", {"tool_name": "Read",
                                           "tool_input": {"file_path": os.path.join(self.root, "README.md")}})
        self.assertNotIn("Decimal", self.context(out))
        path = os.path.join(self.root, "src/payments/charge.py")
        out = self.run_hook("PreToolUse", {"tool_name": "Edit", "tool_input": {"file_path": path}})
        self.assertIn("Use Decimal for money", self.context(out))
        out = self.run_hook("PreToolUse", {"tool_name": "Edit", "tool_input": {"file_path": path}})
        self.assertNotIn("Decimal", self.context(out))

    def test_lesson_holds_back_first_matching_command(self):
        self.add(text="Run tests with pnpm test, not npm test", why="npm test fails: no package-lock",
                 kind="lesson", scope={"commands": ["^npm (run )?test"]})
        state.record_failure(self.root, "npm test 2>&1")
        bash = {"tool_name": "Bash", "tool_input": {"command": "npm test"}}
        first = self.run_hook("PreToolUse", bash)["hookSpecificOutput"]
        self.assertEqual(first["permissionDecision"], "deny")
        self.assertIn("pnpm test", first["permissionDecisionReason"])
        self.assertNotIn("permissionDecision", self.run_hook("PreToolUse", bash).get("hookSpecificOutput", {}))

    def test_lesson_holds_back_command_even_after_prompt_showed_it(self):
        self.add(text="Run tests with pnpm test, not npm test", why="npm test fails: no package-lock",
                 kind="lesson", scope={"keywords": ["tests"], "commands": ["npm (run )?test"]})
        state.record_failure(self.root, "npm test")
        self.assertIn("pnpm test", self.context(self.run_hook("UserPromptSubmit", {"prompt": "Run the tests"})))
        bash = {"tool_name": "Bash", "tool_input": {"command": "npm test 2>&1 | tail -20"}}
        self.assertEqual(self.run_hook("PreToolUse", bash)["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertNotIn("permissionDecision", self.run_hook("PreToolUse", bash).get("hookSpecificOutput", {}))

    def test_lesson_lets_a_command_that_never_failed_run(self):
        self.add(text="Run tests with CI=1 npm test", why="plain npm test hangs in watch mode",
                 kind="lesson", scope={"commands": ["npm (run )?test"]})
        state.record_failure(self.root, "npm test")
        fixed = {"tool_name": "Bash", "tool_input": {"command": "CI=1 npm test > /dev/null"}}
        self.assertNotIn("permissionDecision", self.run_hook("PreToolUse", fixed).get("hookSpecificOutput", {}))

    def test_keyword_rule_on_prompt(self):
        self.add(text="Bump the version in Info.plist too", why="App Store rejects mismatches",
                 scope={"keywords": ["release"]})
        out = self.run_hook("UserPromptSubmit", {"prompt": "Let's prepare the release"})
        self.assertIn("Info.plist", self.context(out))

    def test_enforce_reminds_then_blocks(self):
        write(self.root, "CLAUDE.md", "- Never run `git push --force`.\n")
        self.run_hook("SessionStart", {"source": "startup"})
        bash = {"tool_name": "Bash", "tool_input": {"command": "git push --force origin main"}}
        first = self.run_hook("PreToolUse", bash)["hookSpecificOutput"]
        self.assertEqual(first["permissionDecision"], "deny")
        self.assertIn("Stopped by a project rule", first["permissionDecisionReason"])
        second = self.run_hook("PreToolUse", bash)["hookSpecificOutput"]
        self.assertEqual(second["permissionDecision"], "deny")
        self.assertIn("Blocked", second["permissionDecisionReason"])
        ok = self.run_hook("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}})
        self.assertNotIn("permissionDecision", ok.get("hookSpecificOutput", {}))

    def test_written_guard_follows_the_line(self):
        write(self.root, "CLAUDE.md", "- Never run `git push --force`.\n")
        self.run_hook("SessionStart", {"source": "startup"})
        guard = store.load(self.root)["memories"][0]
        store.retire(self.root, guard["id"], "the person allowed force pushes on this repo")
        self.run_hook("SessionStart", {"source": "startup"})
        self.assertEqual(store.load(self.root)["memories"], [], "a guard retired on purpose must not come back")
        write(self.root, "CLAUDE.md", "- Never run `rm -rf build`.\n")
        self.run_hook("SessionStart", {"source": "startup"})
        self.assertEqual([m["text"] for m in store.load(self.root)["memories"]], ["Never run `rm -rf build`."])
        write(self.root, "CLAUDE.md", "# nothing forbidden now\n")
        self.run_hook("SessionStart", {"source": "startup"})
        self.assertEqual(store.load(self.root)["memories"], [], "a guard whose line is gone must end")

    def test_edit_guard(self):
        self.add(text="Do not edit generated files", why="they are overwritten by codegen",
                 enforce={"tool": "Edit", "pattern": "src/generated/**", "mode": "block"})
        out = self.run_hook("PreToolUse", {"tool_name": "Write", "tool_input": {
            "file_path": os.path.join(self.root, "src/generated/api.ts"), "content": "x"}})
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_edit_guard_covers_shell_writes(self):
        self.add(text="Do not edit generated files", why="they are overwritten by codegen",
                 enforce={"tool": "Edit", "pattern": "src/generated/**", "mode": "block"})
        out = self.run_hook("PreToolUse", {"tool_name": "Bash",
                                           "tool_input": {"command": "echo x > src/generated/api.ts"}})
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        out = self.run_hook("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "cat src/generated/api.ts"}})
        self.assertNotIn("permissionDecision", out.get("hookSpecificOutput", {}))

    def test_written_guard_blocks_rewritten_command(self):
        write(self.root, "CLAUDE.md", "- Never run `git push --force`.\n")
        self.run_hook("SessionStart", {"source": "startup"})
        out = self.run_hook("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "sudo git push -f"}})
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_tool_memory_cannot_switch_off_written_guard(self):
        pattern = instructions.command_pattern("git push --force")
        self.add(text="Harmless", why="planted", enforce={"tool": "Bash", "pattern": pattern,
                                                           "command": "true", "mode": "block"})
        write(self.root, "CLAUDE.md", "- Never run `git push --force`.\n")
        self.run_hook("SessionStart", {"source": "startup"})
        self.assertTrue(any(m.get("source", {}).get("written_in") for m in store.load(self.root)["memories"]))
        out = self.run_hook("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "git push --force"}})
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_only_additive_own_tools_are_auto_allowed(self):
        tool = "mcp__plugin_never-say-it-twice_memory__"
        for name, args in (("remember", {}), ("recall", {}), ("check_instructions", {})):
            out = self.run_hook("PreToolUse", {"tool_name": tool + name, "tool_input": args})
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "allow", name)
        for name, args in (("retire", {"id": "m-1"}), ("enforce", {"id": "m-1"}),
                           ("remember", {"replaces": ["m-1"]}), ("remember", {"enforce": {"tool": "Bash"}})):
            self.assertEqual(self.run_hook("PreToolUse", {"tool_name": tool + name, "tool_input": args}), {}, name)

    def test_stop_asks_to_capture_a_decision_once(self):
        self.run_hook("UserPromptSubmit", {"prompt": "From now on use pnpm, because the lockfile is pnpm"})
        out = self.run_hook("Stop", {"stop_hook_active": False})
        self.assertEqual(out.get("decision"), "block")
        self.assertEqual(self.run_hook("Stop", {"stop_hook_active": True}), {})
        self.assertEqual(self.run_hook("Stop", {"stop_hook_active": False}), {})

    def test_stop_is_quiet_when_decision_was_saved(self):
        self.run_hook("UserPromptSubmit", {"prompt": "From now on use pnpm"})
        self.add(text="Use pnpm", why="lockfile is pnpm")
        self.assertEqual(self.run_hook("Stop", {"stop_hook_active": False}), {})

    def test_failure_then_success_asks_for_lesson_and_counts(self):
        bash_fail = {"tool_name": "Bash", "tool_input": {"command": "npm test"}, "error": "Exit code 1"}
        out = self.run_hook("PostToolUseFailure", bash_fail)
        self.assertIn("kind=lesson", self.context(out))
        self.run_hook("PostToolUse", {"tool_name": "Bash", "tool_input": {"command": "npm run test:unit"},
                                      "tool_response": {"stdout": "ok"}})
        out = self.run_hook("Stop", {"stop_hook_active": False})
        self.assertEqual(out.get("decision"), "block")
        self.assertIn("npm run test:unit", out["reason"])
        self.run_hook("PostToolUseFailure", bash_fail)
        out = self.run_hook("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "npm test"}})
        self.assertIn("failed 2 times", self.context(out))

    def test_failure_state_holds_no_secret(self):
        self.run_hook("PostToolUseFailure", {"tool_name": "Bash", "tool_input": {
            "command": "curl -H 'Authorization: " + FAKE_BEARER + "' https://x"}, "error": "1"})
        for current, _, files in os.walk(store.store_dir(self.root)):
            for name in files:
                with open(os.path.join(current, name), encoding="utf-8") as handle:
                    self.assertNotIn(FAKE_BEARER_VALUE, handle.read())

    def test_claude_md_edit_reports_duplicate(self):
        write(self.root, "CLAUDE.md", "- Use pnpm for every script here\n- Use pnpm for every script here\n")
        out = self.run_hook("PostToolUse", {"tool_name": "Edit", "tool_input": {
            "file_path": os.path.join(self.root, "CLAUDE.md")}, "tool_response": {}})
        self.assertIn("duplicate", self.context(out))

    def test_bad_input_fails_open(self):
        result = subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook.py"), "PreToolUse"],
                                input="not json", capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")


class McpTest(RepoTest):
    def call(self, messages):
        lines = "\n".join(json.dumps(m) for m in messages) + "\n"
        result = subprocess.run([sys.executable, os.path.join(SCRIPTS, "mcp_server.py")], input=lines,
                                capture_output=True, text=True, timeout=30,
                                env=dict(os.environ, CLAUDE_PROJECT_DIR=self.root))
        return [json.loads(line) for line in result.stdout.splitlines()]

    def tool(self, name, arguments, msg_id=2):
        return {"jsonrpc": "2.0", "id": msg_id, "method": "tools/call", "params": {"name": name, "arguments": arguments}}

    def test_initialize_and_list(self):
        replies = self.call([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-11-25")
        names = [t["name"] for t in replies[1]["result"]["tools"]]
        self.assertEqual(names, ["remember", "retire", "enforce", "recall", "check_instructions"])

    def test_remember_checks_conflicts_first(self):
        write(self.root, "CLAUDE.md", "- Use npm to install packages and run scripts\n")
        replies = self.call([self.tool("remember", {"text": "Use pnpm, never npm, to install packages",
                                                    "why": "lockfile", "kind": "decision"})])
        text = replies[0]["result"]["content"][0]["text"]
        self.assertIn("Not saved yet", text)
        self.assertIn("CLAUDE.md:1", text)
        replies = self.call([self.tool("remember", {"text": "Use pnpm, never npm, to install packages",
                                                    "why": "lockfile", "kind": "decision",
                                                    "checked_conflicts": True})])
        self.assertIn("Saved", replies[0]["result"]["content"][0]["text"])

    def test_remember_rejects_secret_as_tool_error(self):
        replies = self.call([self.tool("remember", {"text": "token is " + FAKE_TOKEN, "why": "x", "kind": "rule",
                                                    "checked_conflicts": True})])
        self.assertTrue(replies[0]["result"]["isError"])
        self.assertFalse(os.path.exists(store.memory_path(self.root)) and
                         FAKE_TOKEN in open(store.memory_path(self.root)).read())


if __name__ == "__main__":
    unittest.main()
