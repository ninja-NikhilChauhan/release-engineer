"""The Bug-Hunting Squad's tester from Week 3, checking a new feature before it ships: it uses the app built on
the ticket's branch in a real browser, reads the page after every action, and files a bug report when the page
breaks an acceptance criterion. A report counts only if replay (no model) shows the bug again.
Run by the MCP server: python -m team.tester <ticket> (reads runs/<ticket>/plan.json)."""
import json
import re
import sys

import team.browser_tools as tools
from app_repo import APP_DIR, load, run_dir, running_app, save
from loop import describe, run_agent, schema

REASONING = "medium"                   # Week 3, 29 Nov: at "low" the tester lost the order of steps

TESTER_PROMPT = (
    "You are the tester in a release team, checking a new feature of a web app in a real browser before it "
    "ships. Use the site the way a customer would: navigate, click, type, and read the page after every action. "
    "Do not assume an action worked; look at what the page shows. Check each acceptance criterion you are given. "
    "When the page breaks one, file a report with file_report while you are on the page that shows it. Report only "
    "what you saw. When you are done, reply with one line per criterion: PASS or FAIL, and what you saw.")


def text(description):
    return {"type": "string", "description": description}


REF = {"type": "integer", "description": "The element's number from the last page read, such as 3 for [3]."}
SCHEMAS = [
    schema("navigate", "Open a page of the site, such as '/' or '/cart'.", {"path": text("The path, starting with /.")},
           ["path"]),
    schema("read_page", "Read the current page again: its text, and every element you can use, numbered."),
    schema("click", "Click an element by its number from the last page read. Returns the page after the click.",
           {"ref": REF}, ["ref"]),
    schema("type_text", "Type into a text box by its number from the last page read, replacing what was there.",
           {"ref": REF, "text": text("What to type.")}, ["ref", "text"]),
    schema("file_report", "File a bug report from the page you are on, when it breaks an acceptance criterion.",
           {"title": text("The bug in a few words."), "expected": text("What the criterion says should happen."),
            "actual": text("What happened instead."),
            "evidence": text("Text copied exactly from this page that shows the bug: one or more whole lines.")},
           ["title", "expected", "actual", "evidence"]),
]
REPORTS = None                          # runs/<ticket>/reports, set by main()


def clean(evidence):
    """Evidence as the page shows it: element numbers such as [32] are not part of the page."""
    return re.sub(r"\[\d+\] ", "", evidence).strip()


def page_shows(page_text, evidence):
    """True if every line of the evidence is on the page. file_report and replay use the same test."""
    lines = [line.strip() for line in clean(evidence).splitlines() if line.strip()]
    return bool(lines) and all(line in page_text for line in lines)


def file_report(title, expected, actual, evidence):
    """Save a bug report from the page the tester is on. The steps are the browser actions recorded so far."""
    if not all(part.strip() for part in (title, expected, actual, evidence)):
        return "Not filed: title, expected, actual and evidence are all needed."
    if tools.browser.steps and tools.browser.steps[-1]["action"] == "type":
        return "Not filed: you typed into a box and sent nothing. Click the form's button, then read the page."
    if not page_shows(tools.browser.text(), evidence):
        return f"Not filed: the page you are on does not show {clean(evidence)!r}. Copy whole lines from the page."
    number = len(list(REPORTS.glob("R*.json"))) + 1
    report = {"id": f"R{number}", "title": title, "expected": expected, "actual": actual,
              "evidence": clean(evidence), "steps": list(tools.browser.steps), "screenshot": tools.screenshot(f"R{number}")}
    (REPORTS / f"R{number}.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return f"Filed R{number}: {title}. Replay will check that it reproduces."


def run_step(browser, step):
    """Do one recorded step again in a replay's browser."""
    if step["action"] == "new_session":
        browser.new_session(step["person"])
    elif browser.current != step["person"]:
        browser.switch(step["person"])
    if step["action"] == "navigate":
        browser.page.goto(browser.base_url + step["path"])
    elif step["action"] == "click":
        browser.page.click(step["selector"], timeout=5000)
        browser.settle()
    elif step["action"] == "type":
        browser.page.fill(step["selector"], step["text"], timeout=5000)


def replay(report, folder=None):
    """Run a report's steps again, in a fresh browser on a fresh copy of the app, with no model."""
    with running_app(folder) as url:
        browser = tools.Browser(url)
        try:
            for step in report["steps"]:
                run_step(browser, step)
            return page_shows(browser.text(), report["evidence"])
        except Exception:
            return False
        finally:
            browser.close()


def compact(messages):
    """Keep only the newest page read in full (Week 3): older pages are cut to what was done and where."""
    for m in [m for m in messages if m.get("role") == "tool" and "[person " in m["content"]][:-1]:
        lines = m["content"].split("\n")
        header = next((i for i, line in enumerate(lines[:2]) if line.startswith("[person ")), None)
        if header is not None and len(lines) > header + 1:
            m["content"] = "\n".join(lines[:header + 1]) + " (an older page, shortened)"


def mission(plan):
    criteria = [c for task in plan["tasks"] for c in task["acceptance_criteria"]]
    return (f"The feature: {plan['title']}\n\nWhat to do: {plan['browser_check']}\n\nThe acceptance criteria:\n"
            + "\n".join(f"- {c}" for c in criteria))


def test_feature(number):
    """The tester's run on the ticket's branch: the reports that reproduce, the false alarms, and the run."""
    global REPORTS
    plan = load(number, "plan")
    REPORTS = run_dir(number) / "reports"
    REPORTS.mkdir(exist_ok=True)
    tools.EVIDENCE = run_dir(number) / "evidence"
    actions = {"navigate": tools.navigate, "read_page": tools.read_page, "click": tools.click,
               "type_text": tools.type_text, "file_report": file_report}
    with running_app(APP_DIR) as url:
        tools.start(url)
        try:
            run = run_agent(TESTER_PROMPT, mission(plan), actions, SCHEMAS, compact=compact, reasoning=REASONING)
        finally:
            tools.stop()
    print(describe(run))
    filed = [json.loads(path.read_text()) for path in sorted(REPORTS.glob("R*.json"))]
    real = [report for report in filed if replay(report, APP_DIR)]
    return {"bugs": real, "false_alarms": len(filed) - len(real), "said": run["text"], "status": run["status"],
            "tokens": run["tokens"]}


if __name__ == "__main__":
    number = int(sys.argv[1])
    result = test_feature(number)
    save(number, "test", result)
    print(json.dumps({k: v for k, v in result.items() if k != "bugs"} | {"bugs": [b["title"] for b in result["bugs"]]},
                     indent=2, ensure_ascii=False))
