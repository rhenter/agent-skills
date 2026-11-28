#!/usr/bin/env python3
"""Claude Code PreToolUse hook that enforces the git-conventions skill."""

import json
import os
import re
import shlex
import subprocess
import sys

SKILL = "git-conventions"
ALLOWED_EMAILS = {"henter.r@gmail.com"}  # add other emails of yours here

GIT = r"\bgit(?:\s+(?:-[Cc]\s+(?:\"[^\"]*\"|'[^']*'|\S+)|--[\w-]+(?:=\S+)?))*\s+"
GIT_ACTION = re.compile(GIT + r"(commit|merge|revert|rebase|cherry-pick|am|tag|push)(?![\w-])")
PR_ACTION = re.compile(
    r"\b(?:gh\s+pr\s+(?:create|edit|merge)|glab\s+mr\s+(?:create|update|merge))\b"
)
FORBIDDEN = re.compile(
    r"co-authored-by\s*:|claude-session|claude\.ai/code/session|🤖|"
    r"generated\s+(?:with|by)\W*(?:claude|codex|opencode|copilot|chatgpt|anthropic|ai\b)",
    re.IGNORECASE,
)
OVERRIDE = re.compile(
    r"(?:^|\s)--author(?:=|\s)|\buser\.(?:name|email)=|\bGIT_(?:AUTHOR|COMMITTER)_(?:NAME|EMAIL)="
)
SET_IDENTITY = re.compile(
    GIT + r"config(?:\s+--(?:global|local|system|worktree|add|replace-all))*"
    r"(?:\s+set)?\s+user\.(?:name|email)[ \t]+[^\s;&|)]"
)
MESSAGE_FILE = re.compile(
    r"(?:\s-F|\s--file|\s--body-file)(?:\s+|=)(\"[^\"]+\"|'[^']+'|[^\s;&|]+)"
)


def block(reason):
    print(f"[git-conventions] BLOCKED: {reason}", file=sys.stderr)
    sys.exit(2)


def skill_loaded(transcript_path):
    try:
        with open(transcript_path, encoding="utf-8") as transcript:
            for line in transcript:
                if f"<command-name>/{SKILL}</command-name>" in line:
                    return True
                try:
                    content = json.loads(line)["message"]["content"]
                except (ValueError, KeyError, TypeError):
                    continue
                for item in content if isinstance(content, list) else []:
                    if (
                        isinstance(item, dict)
                        and item.get("type") == "tool_use"
                        and item.get("name") == "Skill"
                        and item.get("input", {}).get("skill", "").split(":")[-1] == SKILL
                    ):
                        return True
    except OSError:
        return False
    return False


def unquote(value):
    try:
        return shlex.split(value)[0]
    except (ValueError, IndexError):
        return value


def work_dir(command, cwd):
    """Best effort: follow `cd <dir>` and `git -C <dir>`."""
    pattern = r"(?:\bcd\s+|\bgit\s+-C\s+)(\"[^\"]+\"|'[^']+'|[^\s;&|]+)"
    for match in re.finditer(pattern, command):
        path = os.path.join(cwd, os.path.expanduser(unquote(match.group(1))))
        if os.path.isdir(path):
            cwd = path
    return cwd


def git(cwd, *args):
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else ""


def check_text(text, source):
    found = FORBIDDEN.search(text)
    if found:
        block(f"forbidden attribution '{found.group(0)}' in {source}.")


def main():
    data = json.load(sys.stdin)
    command = data.get("tool_input", {}).get("command", "")
    if SET_IDENTITY.search(command):
        block("changing user.name or user.email is not allowed.")

    actions = set(GIT_ACTION.findall(command))
    if not actions and not PR_ACTION.search(command):
        return

    # Subagents are not checked for skill loading; all other rules still apply.
    if not data.get("agent_id") and not skill_loaded(data.get("transcript_path", "")):
        block(f"load the '{SKILL}' skill with the Skill tool, then retry.")

    if OVERRIDE.search(command):
        block("overriding the Git identity or author is not allowed.")
    check_text(command, "the command")

    cwd = work_dir(command, data.get("cwd") or os.getcwd())
    for match in MESSAGE_FILE.finditer(command):
        path = os.path.join(cwd, os.path.expanduser(unquote(match.group(1))))
        if os.path.isfile(path):
            with open(path, encoding="utf-8", errors="replace") as message:
                check_text(message.read(), path)

    if actions - {"push"}:
        for variable in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
            identity = git(cwd, "var", variable)
            email = re.search(r"<([^>]*)>", identity)
            if email and email.group(1).lower() not in ALLOWED_EMAILS:
                block(f"{variable} uses '{email.group(1)}', which is not an allowed email.")

    if "push" in actions:
        log = git(cwd, "log", "HEAD", "--not", "--remotes", "--format=%x00%ce%x01%B")
        for entry in filter(None, log.split("\0")):
            email, _, message = entry.partition("\x01")
            if email.lower() not in ALLOWED_EMAILS:
                block(f"an unpushed commit was committed by '{email}'.")
            check_text(message, "an unpushed commit")


if __name__ == "__main__":
    main()
