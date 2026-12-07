"""Building a planned ticket with Mini Claude Code (the Week 2 handoff): write a brief that carries everything the
builder needs, run Mini Claude Code on the ticket's branch, then check the result ourselves and commit it.
Run by the MCP server: python -m team.builder <ticket> (reads runs/<ticket>/plan.json)."""
import ast
import json
import os
import subprocess
import sys

from app_repo import APP_DIR, HERE, git, load, passed_count, run_dir, save, tests_pass

JOB = ["## Your job",
       "1. Read tests/conftest.py, the sample data it loads, and one existing test that checks a page. Write your "
       "tests the same way: pages are HTML, so check the text of client.get(...).text.",
       "2. Add {test_file} with one test for each acceptance criterion of task {task}, using the ticket's own "
       "examples (a named item and the exact text it should show). If a page needs something first (such as "
       "items in the cart before checkout), set it up in the test the way a shopper would. Run the tests and see "
       "the new ones fail. {test_file} is yours: change it as often as you need.",
       "3. Change the app's code until every test passes. Build only task {task}: the tasks before it are built "
       "already. You may change the files the build order names, the app modules they use, and the pages.",
       "Never change an existing test or the sample data, and never write a test that depends on the order of "
       "things on a page."]
# Without the sample data and the ticket's examples, Mini Claude Code in our test runs wrote vague tests, then
# renamed a product in the sample data to make one pass, and ran out of tokens.


def test_file(plan, task):
    """tests/test_promo.py for a one-task plan; tests/test_promo_2.py for task 2 of several."""
    return plan["test_file"] if len(plan["tasks"]) == 1 else plan["test_file"].replace(".py", f"_{task}.py")


def brief(number, plan, task):
    """The builder's brief for one task: the ticket as filed, every task in build order with its criteria and
    files, then the job for this task."""
    ticket = (run_dir(number) / "ticket.txt").read_text()
    lines = [f"# Ticket #{number}: {plan['title']}", "", "## The ticket as it was filed", ticket, "", "## Build order"]
    for n, step in enumerate(plan["tasks"], start=1):
        lines.append(f"{n}. {step['title']}" + (" (built already)" if n < task else " (this task)" if n == task else ""))
        lines += [f"   - {criterion}" for criterion in step["acceptance_criteria"]]
        lines.append(f"   Files: {', '.join(step['files'] + [f + ' (new)' for f in step['new_files']])}")
    job = [line.format(test_file=test_file(plan, task), task=task) for line in JOB]
    context = ["", "## Existing test setup (provided, read-only)",
               "These are the current repository files, supplied so you do not need to guess fixture names or "
               "re-read them. add is an ordinary helper imported from conftest, not a pytest fixture."]
    for path in ("tests/conftest.py", "tests/test_orders.py"):
        if (APP_DIR / path).is_file():
            context += [f"### {path}", "```python", (APP_DIR / path).read_text(), "```"]
    return "\n".join(lines + [""] + job + context) + "\n"


def may_change(plan):
    """The files Mini Claude Code may change: the plan's files, the app modules they import (and theirs, and so
    on), and the page templates. The sample data and the existing tests are not among them.
    With only the plan's files, #214 could not save a promo code the plan forgot to place."""
    files = {path for task in plan["tasks"] for path in task["files"] + task["new_files"]}
    waiting = [path for path in files if path.endswith(".py")]
    while waiting:
        path = APP_DIR / waiting.pop()
        if not path.is_file():
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                module = node.module.replace(".", "/") + ".py"
                if (APP_DIR / module).is_file() and module not in files:
                    files.add(module)
                    waiting.append(module)
    pages = {str(p.relative_to(APP_DIR)) for p in APP_DIR.rglob("*.html") if "tests" not in p.parts}
    return sorted(files | pages)


def run_mini_claude_code(task, finish_line, may_change=()):
    """Mini Claude Code, unattended (no run_python: nobody is there to approve it), in the app's folder. With
    may_change, it can change only those files (and add new tests). Returns how its run ended: its DONE or
    STOPPED line, so a ticket says why a build stopped (without it, a daily limit read as a missing test)."""
    env = {**os.environ, "MCC_WORKDIR": str(APP_DIR), "MCC_UNATTENDED": "1", "MCC_MAY_CHANGE": ",".join(may_change)}
    ended = ""
    with subprocess.Popen([sys.executable, "-u", "-m", "team.mini_claude_code", task, *finish_line], cwd=HERE, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as run:
        for line in run.stdout:
            print(line, end="", flush=True)              # the trace still goes to the builder's log as it happens
            if line.startswith(("DONE", "STOPPED")):
                ended = line.strip()
    return ended


def commit_all(message):
    if git("status", "--porcelain"):
        git("add", "-A")
        git("commit", "-qm", message)


def build(number):
    plan = load(number, "plan")
    branch = plan["branch"]
    if git("status", "--porcelain"):
        return {"status": "not built", "summary": "the app's folder has uncommitted changes"}
    if git("branch", "--list", branch):
        return {"status": "not built", "summary": f"branch {branch} already exists; delete it to build again"}
    git("switch", "-q", "-c", branch, "main")
    try:
        allowed = may_change(plan)
        for task in range(1, len(plan["tasks"]) + 1):     # one run per task: a fresh, small conversation each time
            print(f"\n=== Task {task} of {len(plan['tasks'])}: {plan['tasks'][task - 1]['title']}", flush=True)
            ended = run_mini_claude_code(brief(number, plan, task), [test_file(plan, task), "tests"], allowed) or ""
            passed, summary = tests_pass()
            commit_all(f"Ticket #{number}, task {task}: {plan['tasks'][task - 1]['title']}")
            made_test = (APP_DIR / test_file(plan, task)).exists()
            if not (passed and made_test):
                where = f"task {task} of {len(plan['tasks'])}"
                why = f" · Mini Claude Code stopped: {ended.removeprefix('STOPPED, NOT DONE: ')}" if ended.startswith("STOPPED") else ""
                return {"status": "not built", "branch": branch, "tests_passed": 0,
                        "summary": (f"{where}: {summary}" if made_test else f"{where}: no {test_file(plan, task)}") + why}
    finally:
        git("switch", "-q", "main")
    return {"status": "built", "branch": branch, "summary": summary, "tests_passed": passed_count(summary)}


if __name__ == "__main__":
    number = int(sys.argv[1])
    result = build(number)
    save(number, "build", result)
    print(json.dumps(result, indent=2))
