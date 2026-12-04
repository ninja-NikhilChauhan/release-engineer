"""The Bug-Hunting Squad from Week 3 on a feature branch: the tester checks the feature in a real browser, a bug
that reproduces goes to the fixer (Mini Claude Code: a failing test first, then the fix), and the reviewer gives
the verdict. Run by the MCP server: python -m team.squad <ticket> (reads runs/<ticket>/plan.json)."""
import json
import sys

from app_repo import git, load, save
from team import reviewer, tester
from team.builder import commit_all, run_mini_claude_code


def steps_in_words(report):
    """The recorded steps as numbered lines, with the forms the page sent (Week 3)."""
    words = []
    for n, step in enumerate(report["steps"], start=1):
        what = {"navigate": f"opens {step.get('path')}", "click": f"clicks {step.get('label')}",
                "type": f"types {step.get('text')!r} into {step.get('label')}",
                "new_session": "opens a second browser", "switch_session": "goes back to their browser"}[step["action"]]
        words.append(f"{n}. {step['person']} {what}")
        words += [f"   the page sent: {form}" for form in step.get("sent", [])]
    return words


def fix_brief(report):
    test_file = f"tests/test_fix_{report['id'].lower()}.py"
    lines = [f"# Fix {report['id']}: {report['title']}", "", "## What the tester did, in a real browser"]
    lines += steps_in_words(report)
    lines += ["", f"Expected: {report['expected']}", f"Actual: {report['actual']}",
              f"The page showed: {report['evidence']}", "", "## Your job",
              f"1. Add {test_file} with a test that sends the requests the page sent, and fails while the page "
              "still shows what the tester saw. Read tests/conftest.py first; pages are HTML, so check "
              "client.get(...).text.",
              "2. Fix the app's code until every test passes. Never change an existing test, and never change "
              "the app's sample data to make the bug go away."]
    return "\n".join(lines) + "\n", test_file


def squad(number):
    plan = load(number, "plan")
    git("switch", "-q", plan["branch"])
    try:
        found = tester.test_feature(number)
        fixed = 0
        for report in found["bugs"][:1]:                  # one fix per run keeps a run inside the day's tokens
            task, test_file = fix_brief(report)
            run_mini_claude_code(task, [test_file, "tests"])
            commit_all(f"Fix {report['id']}: {report['title']}")
            fixed += int(not tester.replay(report))
    finally:
        git("switch", "-q", "main")
    verdict = reviewer.review(number)
    return {"bugs": len(found["bugs"]), "fixed": fixed, "false_alarms": found["false_alarms"],
            "tester_said": found["said"], "verdict": verdict["verdict"], "reasons": verdict["reasons"],
            "tokens": found["tokens"] + verdict["tokens"]}


if __name__ == "__main__":
    number = int(sys.argv[1])
    result = squad(number)
    save(number, "squad", result)
    print(json.dumps(result, indent=2, ensure_ascii=False))
