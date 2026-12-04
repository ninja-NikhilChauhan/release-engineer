"""The Bug-Hunting Squad's reviewer from Week 3, reviewing a feature branch: it trusts nobody, not even the
builder. Code checks what can be checked (no model): the branch adds a test, changes no existing test, changes
the app's code, its new tests fail on main and every test passes on the branch. Then one model call reads the
change against the acceptance criteria. Run by the MCP server: python -m team.reviewer <ticket>."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from app_repo import git, load, save, tests_pass
from loop import call_model

VERDICT_FORMAT = {"type": "json_schema", "json_schema": {"name": "verdict", "schema": {
    "type": "object", "additionalProperties": False, "required": ["verdict", "reason"],
    "properties": {"verdict": {"type": "string", "enum": ["accept", "reject"]},
                   "reason": {"type": "string", "description": "One or two sentences."}}}}}
REVIEW_PROMPT = (
    "You are the reviewer in a release team. You did not write this change, and you trust nobody. The automatic "
    "checks have passed: new tests fail on main and pass on the branch, no existing test changed, every test "
    "passes. Read the ticket's acceptance criteria and the change to the app's code. Accept only if the change "
    "does what the criteria say and nothing the ticket did not ask for. Reply as JSON.")


def changed_files(branch):
    """(status, path) for every file the branch changes compared with main: A added, M modified, D deleted."""
    lines = git("diff", "--name-status", f"main...{branch}").splitlines()
    return [(line.split("\t")[0], line.split("\t")[-1]) for line in lines if line.strip()]


def passes_on(ref, paths=("tests",), tests_from=None):
    """Do these tests pass on a commit? tests_from copies the test files from another branch first, to run the
    branch's new tests against main. Uses a temporary worktree, so the app's folder is not touched."""
    folder = Path(tempfile.mkdtemp()) / "check"
    git("worktree", "add", "-q", "--detach", str(folder), ref)
    try:
        for path in (paths if tests_from else []):
            (folder / path).write_text(git("show", f"{tests_from}:{path}"))
        return tests_pass(folder, paths)
    finally:
        git("worktree", "remove", "--force", str(folder))
        shutil.rmtree(folder.parent, ignore_errors=True)


def checks(branch):
    """What is wrong with a branch, as sentences. Empty means every check passed."""
    files = changed_files(branch)
    changed_tests = [path for status, path in files if path.startswith("tests/") and status != "A"]
    new_tests = [path for status, path in files if path.startswith("tests/") and status == "A"]
    app_code = [path for status, path in files if not path.startswith("tests/")]
    problems = []
    if changed_tests:
        problems.append(f"it changes existing tests: {', '.join(changed_tests)}")
    if not new_tests:
        problems.append("it adds no test")
    if not app_code:
        problems.append("it changes no app code, only tests")
    if new_tests and passes_on("main", new_tests, tests_from=branch)[0]:
        problems.append("its new tests pass on main too, so they prove nothing about the change")
    passed, summary = passes_on(branch)
    if not passed:
        problems.append(f"tests fail on the branch ({summary})")
    return problems


def review(number):
    """The verdict on the ticket's branch: {'verdict': 'accept' or 'reject', 'reasons': [...]}. A failed check
    rejects it without asking the model."""
    plan = load(number, "plan")
    problems = checks(plan["branch"])
    if problems:
        return {"verdict": "reject", "reasons": problems, "tokens": 0}
    criteria = "\n".join(f"- {c}" for task in plan["tasks"] for c in task["acceptance_criteria"])
    change = git("diff", f"main...{plan['branch']}", "--", ".", ":(exclude)tests")[:6000]
    response = call_model([{"role": "system", "content": REVIEW_PROMPT},
                           {"role": "user", "content": f"The ticket: {plan['title']}\nAcceptance criteria:\n{criteria}"
                                                       f"\n\nThe change to the app:\n{change}"}],
                          response_format=VERDICT_FORMAT)
    verdict = json.loads(response.choices[0].message.content)
    return {"verdict": verdict["verdict"], "reasons": [verdict["reason"]], "tokens": response.usage.total_tokens}


if __name__ == "__main__":
    number = int(sys.argv[1])
    result = review(number)
    save(number, "review", result)
    print(json.dumps(result, indent=2, ensure_ascii=False))
