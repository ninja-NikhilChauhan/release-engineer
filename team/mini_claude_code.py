"""Mini Claude Code from Week 1, as the Release Engineer's builder (and the squad's fixer, as in Week 3). It
works in the folder named by MCC_WORKDIR; list_files skips .git; an unreadable reply is retried; with no
keyboard, approval is no; it may add new test files, while the tests that existed when the run started stay
read-only. The tests it runs get app_env(): the code it writes never sees a key or a token.
Run by the MCP server: python -m team.mini_claude_code "<task>" [tests that must pass]"""
import inspect
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from app_repo import APP_DIR, app_env
from groq import APIConnectionError, APIStatusError, BadRequestError, Groq, RateLimitError
import free_tier

client = free_tier.Client()          # supplied provider fallback; the loop still handles per-minute waits
MODEL = "openai/gpt-oss-120b"

WORKDIR = Path(os.environ.get("MCC_WORKDIR", APP_DIR)).resolve()   # the only folder it may touch
MAX_STEPS = 25                        # stop condition: most model calls per run
TOKEN_BUDGET = 75_000                 # bounded per-task allowance; the supplied client handles provider limits
MIN_SECONDS_BETWEEN_CALLS = 3         # pacing: space out model calls
MAX_WAIT_SECONDS = 120                # a longer wait usually means a daily limit: stop instead (a 64-second wait was not)
OUTPUT_LIMIT = 2500                   # characters of test or run output sent back to the model
FILE_LIMIT = 20_000                   # read_file returns whole files up to this size
FINISH_LINE = ["tests"]               # the tests this task must pass; set from the command line
EXISTING_TESTS = {p.resolve() for p in (WORKDIR / "tests").rglob("*.py")}   # read-only for this run
MAY_CHANGE = {(WORKDIR / p).resolve() for p in os.environ.get("MCC_MAY_CHANGE", "").split(",") if p}   # empty: any

SYSTEM_PROMPT = (
    "You are Mini Claude Code, a coding agent working inside one project folder. "
    "You build one ticket per task, following the brief in the task, until the task's tests pass. "
    "Work in this order: read the files the brief names, write the tests it asks for, write the code, run the "
    "tests, read any failures, fix the code, and run the tests again until they pass. "
    "Read only the files you need. To change a file that already exists, use edit_file with a short, "
    "exact piece of its text; use write_file only to create a new file. "
    "Never change an existing test; you may add a new test file. Keep your replies short."
)


# ---------- [boundaries] the working folder and approvals
def safe_path(path):
    """Resolve a path inside WORKDIR, or refuse."""
    full = (WORKDIR / path).resolve()
    if not full.is_relative_to(WORKDIR):
        raise PermissionError(f"'{path}' is outside the working folder")
    return full


def approve(action):
    try:
        answer = input(f"\n>>> The agent wants to {action}. Allow? [y/N] ")
    except EOFError:                      # no keyboard (a script or a pipe): the answer is no
        return False
    return answer.strip().lower() == "y"


def trim(text):
    """Keep the start and the end of long output; pytest prints its summary at the end."""
    if len(text) <= OUTPUT_LIMIT:
        return text
    half = OUTPUT_LIMIT // 2
    return text[:half] + f"\n... [{len(text) - OUTPUT_LIMIT} characters cut] ...\n" + text[-half:]


# ---------- [tools] what the agent can do
def read_file(path):
    full = safe_path(path)
    if not full.is_file():
        return f"Error: '{path}' is not a file."
    text = full.read_text()
    if len(text) > FILE_LIMIT:
        return f"Error: '{path}' is {len(text)} characters, too large to read in one go."
    return text


def not_allowed(full):
    """Why this file may not be changed in this run, or "" if it may. New test files are always allowed."""
    if full in EXISTING_TESTS:
        return "Refused: existing tests are read-only. Change the code, or add a new test file."
    new_test = full.parent == (WORKDIR / "tests").resolve() and full not in EXISTING_TESTS   # added in this run
    if MAY_CHANGE and full not in MAY_CHANGE and not new_test:
        names = ", ".join(sorted(str(p.relative_to(WORKDIR)) for p in MAY_CHANGE))
        return (f"Refused: the plan lets you change only {names}, and new test files. If the task cannot be built "
                "without this file, stop and say which file the plan is missing.")
    return ""


def write_file(path, content):
    full = safe_path(path)
    if not_allowed(full):
        return not_allowed(full)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content)
    return f"Wrote {len(content)} characters to {path}."


def run_python(code):
    if not approve("run this Python code:\n" + code):
        return "The user did not allow this code to run. Use run_tests to check your work."
    try:
        r = subprocess.run([sys.executable, "-c", code], cwd=WORKDIR,
                           capture_output=True, text=True, timeout=30, env=app_env())
    except subprocess.TimeoutExpired:
        return "Error: the code ran for more than 30 seconds and was stopped."
    return trim(f"exit code {r.returncode}\n{r.stdout}{r.stderr}")


# ---------- [look] see what is in the project
def list_files():
    """Every file in the project except caches and the database, one per line."""
    skip = ("__pycache__", ".pytest_cache", ".git")
    files = [str(f.relative_to(WORKDIR)) for f in sorted(WORKDIR.rglob("*"))
             if f.is_file() and not any(part in skip for part in f.parts) and not f.name.endswith(".db")]
    return "\n".join(files) or "The folder is empty."


# ---------- [edit] change one exact piece of a file
def edit_file(path, old_text, new_text):
    """Replace one exact piece of a file, so a fix does not resend the whole file."""
    full = safe_path(path)
    if not_allowed(full):
        return not_allowed(full)
    if not full.is_file():
        return f"Error: '{path}' does not exist. Use write_file to create it."
    if not old_text:
        return "Error: old_text is empty. Copy the exact text you want to replace."
    text = full.read_text()
    count = text.count(old_text)
    if count == 0:
        return f"Error: old_text was not found in {path}. Read the file again and copy the text exactly."
    if count > 1:
        return f"Error: old_text appears {count} times in {path}. Include more lines so it matches once."
    new = text.replace(old_text, new_text)
    if full.suffix == ".py":
        try:
            compile(new, path, "exec")            # refuse an edit that would break the file
        except SyntaxError as e:
            return f"Refused: after this edit {path} would not run (line {e.lineno}: {e.msg}). Nothing was changed."
    full.write_text(new)
    return f"Edited {path}: replaced {len(old_text)} characters with {len(new_text)}."


# ---------- [tests] run the tests the lead chose (the finish line)
def drop_outside_frames(output):
    """Leave out traceback frames from files outside the project (Python itself, FastAPI, Jinja2 and so on).
    pytest prints the project's own files as short paths such as pages.py:14; the rest start with .., /, < or C:\\."""
    kept, skipping = [], False
    for line in output.splitlines():
        if re.match(r"\S.*:\d+: in ", line) and (line.startswith(("..", "/", "<")) or line[1:3] == ":\\"):
            skipping = True                       # a frame the model cannot change
        elif not (skipping and line.startswith(" ")):
            skipping = False                      # a frame's source lines are indented under it
            kept.append(line)
    return "\n".join(kept) + "\n"


def run_pytest(paths):
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", *paths],
                           cwd=WORKDIR, capture_output=True, text=True, timeout=120, env=app_env())
    except subprocess.TimeoutExpired:
        return "Error: the tests ran for more than 120 seconds and were stopped."
    status = "ALL TESTS PASSED" if r.returncode == 0 else "TESTS FAILED"
    return trim(drop_outside_frames(f"{status}\n{r.stdout}{r.stderr}"))


def run_tests():
    return run_pytest(FINISH_LINE)                # the lead sets the finish line, not the model


TOOLS = {"list_files": list_files, "read_file": read_file, "write_file": write_file, "edit_file": edit_file,
         "run_python": run_python, "run_tests": run_tests}


# ---------- [schemas] what the model reads about each tool
def schema(name, description, properties=None, required=None):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {}, "required": required or []}}}


TOOL_SCHEMAS = [
    schema("list_files", "List every file in the project folder, to see what exists before reading."),
    schema("read_file", "Read a whole text file in the project, such as the spec, the tests or your code.",
           {"path": {"type": "string", "description": "Path inside the project folder, for example 'SPEC.md' or 'tests/test_settle.py'."}},
           ["path"]),
    schema("write_file", "Create or overwrite a file in the project with the full new content.",
           {"path": {"type": "string", "description": "Path inside the project folder, for example 'settle.py'."},
            "content": {"type": "string", "description": "The complete content of the file."}},
           ["path", "content"]),
    schema("edit_file", "Change an existing file by replacing one exact piece of its text with new text. "
           "Everything in old_text is removed, so to add code next to it, repeat old_text inside new_text. "
           "Use it for fixes and small changes instead of rewriting the whole file.",
           {"path": {"type": "string", "description": "Path inside the project folder, for example 'app.py'."},
            "old_text": {"type": "string", "description": "Text copied exactly from the file. It must appear in the file exactly once."},
            "new_text": {"type": "string", "description": "The text to put in its place."}},
           ["path", "old_text", "new_text"]),
    schema("run_python", "Run a short piece of Python code in the project folder and see its output. "
           "Use it to try something out; use run_tests to check your work.",
           {"code": {"type": "string", "description": "The Python code to run."}}, ["code"]),
    schema("run_tests", "Run this task's tests and see which pass and which fail, with the reasons."),
]
if os.environ.get("MCC_UNATTENDED"):       # run by another agent (the fixer): nobody is at the approval prompt
    del TOOLS["run_python"]
    TOOL_SCHEMAS = [s for s in TOOL_SCHEMAS if s["function"]["name"] != "run_python"]


# ---------- [checking] every request is checked before it runs
def run_tool(call):
    name = call.function.name
    if name not in TOOLS:
        return f"Error: there is no tool named '{name}'. Available tools: {', '.join(TOOLS)}."
    try:
        args = json.loads(call.function.arguments or "{}")
    except json.JSONDecodeError:
        return f"Error: the arguments for {name} were not valid JSON."
    try:
        return TOOLS[name](**args)
    except PermissionError as e:
        return f"Refused: {e}."
    except TypeError as e:
        allowed = ", ".join(inspect.signature(TOOLS[name]).parameters) or "none"
        return f"Error: wrong arguments for {name}: {e}. Its arguments are: {allowed}."


# ---------- [ratelimits] pacing, waiting and retrying
class StopRun(Exception):
    """Raised when the run cannot continue, for example when the daily limit is reached."""


_last_call = 0.0


def call_model(messages, max_attempts=5):
    global _last_call
    for attempt in range(1, max_attempts + 1):
        wait = MIN_SECONDS_BETWEEN_CALLS - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)                                   # pacing: keep calls spaced out
        _last_call = time.monotonic()
        try:
            return client.chat.completions.create(model=MODEL, messages=messages, tools=TOOL_SCHEMAS,
                                                  temperature=0.3, reasoning_effort="low")
        except RateLimitError as e:
            delay = float(e.response.headers.get("retry-after", 2 ** attempt))
            if delay > MAX_WAIT_SECONDS:
                raise StopRun(f"Groq asked us to wait {delay:.0f} seconds, which usually means "
                              "a daily limit has been reached. Try again later.") from e
            print(f"   [rate limited, attempt {attempt}: waiting {delay:.0f}s]")
            time.sleep(delay)                                  # wait as long as the server asks
        except APIConnectionError:                           # the network dropped (classroom Wi-Fi): wait, retry
            print(f"   [no connection to Groq, attempt {attempt}: waiting {2 ** attempt}s]")
            time.sleep(2 ** attempt)
    raise StopRun("still rate limited or offline after several attempts.")


# ---------- [loop] the agent loop with stop conditions
def summary(result):
    """One line for the trace: the first line, plus pytest's result line for test runs."""
    lines = result.strip().splitlines() or ["(empty)"]
    if lines[0].startswith(("ALL TESTS PASSED", "TESTS FAILED")):
        return f"{lines[0]} ({lines[-1].strip(' =')})"
    return lines[0][:100]


def assistant_message(msg):
    entry = {"role": "assistant", "content": msg.content or ""}
    if msg.tool_calls:
        entry["tool_calls"] = [
            {"id": c.id, "type": "function",
             "function": {"name": c.function.name, "arguments": c.function.arguments}}
            for c in msg.tool_calls]
    return entry


def took(started, steps, tokens):
    seconds = int(time.monotonic() - started)
    return f"{steps} steps, {tokens:,} tokens, {seconds // 60}m {seconds % 60:02d}s"


def compact(messages):
    """Shorten what a newer result has replaced, so a long task fits Groq's free limit of about 8,000 tokens per
    request: only the newest test run stays in full (older ones keep their result line), and only the newest read of
    each file (older reads of the same file become a note). Without it, a Demo Day ticket's biggest task was stopped
    by that limit at step 16 with two tests still failing. A file read once is never shortened."""
    calls = {c["id"]: (c["function"]["name"], c["function"]["arguments"])
             for m in messages if m["role"] == "assistant" for c in m.get("tool_calls", [])}
    tests, reads = [], {}
    for m in messages:
        if m["role"] != "tool" or m["tool_call_id"] not in calls:
            continue
        name, arguments = calls[m["tool_call_id"]]
        if name == "run_tests":
            tests.append(m)
        elif name == "read_file":
            try:
                reads.setdefault(json.loads(arguments or "{}").get("path", ""), []).append(m)
            except (json.JSONDecodeError, AttributeError):
                continue
    for m in tests[:-1]:
        if not m["content"].endswith("(an older test run, shortened)"):
            m["content"] = f"{summary(m['content'])} (an older test run, shortened)"
    for path, found in reads.items():
        for m in found[:-1]:
            m["content"] = f"(an older read of {path}, shortened: the newest read is further on)"


def run_agent(task):
    started = time.monotonic()
    goal = f"{task}\n\nThe task is done when these tests pass: {' '.join(FINISH_LINE)}"
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": goal}]
    tokens_used = 0
    for step in range(1, MAX_STEPS + 1):
        if tokens_used >= TOKEN_BUDGET:
            return f"STOPPED, NOT DONE: token budget used up ({took(started, step - 1, tokens_used)})."
        compact(messages)                       # shorten what a newer result has replaced
        try:
            resp = call_model(messages)
        except BadRequestError as e:
            if "tool_use_failed" not in str(e) and "output_parse_failed" not in str(e):
                raise
            print(f"[step {step}] the model wrote a tool call that could not be read; asking it to retry")
            messages.append({"role": "user", "content":
                "Your last message tried to call a tool, but its arguments were not valid JSON, so that "
                "call did not run. Your earlier tool calls did run. Make that call again with valid JSON."})
            continue
        except APIStatusError as e:
            if e.status_code != 413:
                raise
            size = re.search(r"Limit \d+, Requested \d+", str(e))
            return (f"STOPPED, NOT DONE: the conversation is too large for one request "
                    f"({size.group() if size else 'over the limit'}; {took(started, step - 1, tokens_used)}).")
        except StopRun as e:
            return f"STOPPED, NOT DONE: {e}"
        tokens_used += resp.usage.total_tokens
        print(f"[step {step}] model call: {resp.usage.prompt_tokens} tokens in, "
              f"{resp.usage.completion_tokens} out (run total {tokens_used})")
        msg = resp.choices[0].message
        messages.append(assistant_message(msg))
        if not msg.tool_calls:
            return f"STOPPED, NOT DONE: the model stopped before the tests passed. It said: {msg.content}"
        for call in msg.tool_calls:
            print(f"[step {step}] {call.function.name} {call.function.arguments[:80]}")
            result = run_tool(call)
            print(f"           -> {summary(result)}")
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
            if call.function.name == "run_tests" and result.startswith("ALL TESTS PASSED"):
                return f"DONE: the finish line passes ({took(started, step, tokens_used)})."
    return f"STOPPED, NOT DONE: reached the step limit ({took(started, MAX_STEPS, tokens_used)})."


# ---------- [review] show the lead what the run changed
def show_changes():
    """List the files this run changed or created, so the lead knows what to review."""
    r = subprocess.run(["git", "status", "--short", "."], cwd=WORKDIR, capture_output=True, text=True)
    if r.returncode != 0:
        return "(not a git repository: run git init and commit first, so you can review each run)"
    return r.stdout.rstrip() or "(no files changed)"


# ---------- [main] the task and its finish line come from the command line
if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit('Usage: python -m team.mini_claude_code "<task>" [test files that must pass; default: tests]')
    FINISH_LINE = sys.argv[2:] or ["tests"]
    print(run_agent(sys.argv[1]))
    print("\nChanged files (read them with git diff before you commit):")
    print(show_changes())
