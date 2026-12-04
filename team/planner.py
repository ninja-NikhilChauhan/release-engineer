"""The Scrum Master from Week 2, planning one ticket: it reads the repository map instead of the whole repo, asks
the model for the plan as structured output (JSON), checks the plan in code, and sends it back with the
problems if it is wrong. Run by the MCP server: python -m team.planner <ticket> (reads runs/<ticket>/ticket.txt)."""
import ast
import json
import re
import sys
from app_repo import APP_DIR, run_dir, save
from loop import call_model

SEND_BACKS = 2
SKIP = {".git", "__pycache__", ".pytest_cache", "venv", ".venv", ".vercel"}
PLAN_PROMPT = (
    "You are the Scrum Master of a small team of AI agents. Plan one ticket for the app in this repository. "
    "Split it into 1 to 3 tasks in build order, each with acceptance criteria a test can check and every app file "
    "it changes, taken from the repository map: the page templates a person sees, the routes that render them, "
    "and where anything new must be saved (a value shown later, such as on an order page, is saved with the order). Copy the ticket's acceptance criteria as they are written, with their "
    "exact texts and amounts. You "
    "have not seen the app's data, so never add product names, numbers or examples the ticket does not give. "
    "The builder writes one new test file for the whole ticket, so no task is only about tests, and no task "
    "changes a file in tests/. Keep the plan as small as the ticket allows.")
# Without the last four sentences, the planner in our test runs invented "Milk is out of stock" (it has 60)
# and a task that changed tests/conftest.py; the builder, the tester and the fixer all trusted the plan.

TASK = {"type": "object", "additionalProperties": False, "required": ["title", "acceptance_criteria", "files", "new_files"],
        "properties": {
            "title": {"type": "string", "description": "What to build, in a few words."},
            "acceptance_criteria": {"type": "array", "items": {"type": "string"},
                                    "description": "1 to 4 checks with an observable result."},
            "files": {"type": "array", "items": {"type": "string"},
                      "description": "Existing files this task changes, as the repository map shows them."},
            "new_files": {"type": "array", "items": {"type": "string"},
                          "description": "New files this task creates, in folders that exist. Usually empty."}}}
PLAN_FORMAT = {"type": "json_schema", "json_schema": {"name": "plan", "schema": {
    "type": "object", "additionalProperties": False,
    "required": ["title", "branch", "tasks", "test_file", "browser_check"],
    "properties": {
        "title": {"type": "string", "description": "The ticket's title, at most 70 characters."},
        "branch": {"type": "string", "description": "A short branch name such as feat/promo."},
        "tasks": {"type": "array", "items": TASK, "description": "1 to 3 tasks, in the order to build them."},
        "test_file": {"type": "string", "description": "The new test file, such as tests/test_promo.py."},
        "browser_check": {"type": "string", "description": "What a tester should do in a real browser to see the "
                                                           "feature work, starting from the home page '/' and "
                                                           "following its links, and what to look for."}}}}}


def rendered_by():
    """Which functions render each page template, found in the code: {'checkout.html': ['app/checkout/routes.py
    (checkout_page, place)'], ...}. Tells the planner which page a template is."""
    found = {}
    for path in sorted(APP_DIR.rglob("*.py")):
        if SKIP & set(path.relative_to(APP_DIR).parts):
            continue
        tree = ast.parse(path.read_text())
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                for name in set(re.findall(r"[\"']([\w/-]+\.html)[\"']", ast.get_source_segment(path.read_text(), node))):
                    found.setdefault(name, {}).setdefault(str(path.relative_to(APP_DIR)), []).append(node.name)
    return {name: [f"{path} ({', '.join(funcs)})" for path, funcs in where.items()] for name, where in found.items()}


def build_map():
    """The repository map (Week 2): one line per Python file with its docstring's first sentence and its functions,
    one line per page template with the functions that render it, then the other files grouped by folder."""
    lines, others, pages = [], {}, rendered_by()
    for path in sorted(p for p in APP_DIR.rglob("*") if p.is_file() and not SKIP & set(p.relative_to(APP_DIR).parts)):
        name = str(path.relative_to(APP_DIR))
        if path.suffix == ".html" and pages.get(path.name):
            lines.append(f"{name}: a page, rendered by {'; '.join(pages[path.name])}")
            continue
        if path.suffix != ".py" or path.name.startswith(("test_", "conftest")) or path.name == "__init__.py":
            if path.name != "__init__.py" and not path.name.endswith(".db"):
                others.setdefault(str(path.parent.relative_to(APP_DIR)), []).append(path.name)
            continue
        tree = ast.parse(path.read_text())
        summary = (ast.get_docstring(tree) or "").split(". ")[0].split("\n")[0].rstrip(".")
        names = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))]
        lines.append(f"{name}: {summary or '(no docstring)'} [{', '.join(names)}]")
    return "\n".join(lines + [f"{folder}/: {', '.join(names)}" for folder, names in others.items()])


def quoted(text):
    """The exact texts a ticket asks for, in quotes: "Only 2 left", "FRESH50 needs ₹299 of items."."""
    return [q for q in re.findall(r'"([^"\n]{3,})"|“([^”\n]{3,})”', text) for q in q if q]


def check_plan(plan, ticket_text=""):
    """Everything wrong with a plan, as short sentences the model can act on. Empty means accept it."""
    problems = []
    criteria = " ".join(c for task in plan["tasks"] for c in task["acceptance_criteria"])
    problems += [f'the ticket asks for the exact text "{q}"; put it in a criterion word for word'
                 for q in quoted(ticket_text) if q not in criteria]
    if not re.fullmatch(r"feat/[a-z0-9][a-z0-9-]{1,30}", plan["branch"]):
        problems.append("branch must look like feat/promo: lower case letters, digits and dashes after feat/")
    if not 1 <= len(plan["tasks"]) <= 3:
        problems.append("give 1 to 3 tasks")
    for n, task in enumerate(plan["tasks"], start=1):
        if not 1 <= len(task["acceptance_criteria"]) <= 4:
            problems.append(f"task {n} needs 1 to 4 acceptance criteria")
        if not task["files"] and not task["new_files"]:
            problems.append(f"task {n} must name the files it changes or creates")
        problems += [f"task {n}: {path} does not exist; use the map's paths, or put a new file in new_files"
                     for path in task["files"] if not (APP_DIR / path).is_file()]
        problems += [f"task {n}: {path} is a test; the builder writes the tests, so list only app files"
                     for path in task["files"] + task["new_files"] if path.startswith("tests/")]
        problems += [f"task {n}: '{c[:40]}' is about tests; criteria say what the app does"
                     for c in task["acceptance_criteria"] if re.search(r"test_\w*\.py|\bpytest\b", c)]
        problems += [f"task {n}: {path} is not new, or its folder does not exist" for path in task["new_files"]
                     if (APP_DIR / path).exists() or not (APP_DIR / path).parent.is_dir()]
    if not re.fullmatch(r"tests/test_[a-z0-9_]+\.py", plan["test_file"]) or (APP_DIR / plan["test_file"]).exists():
        problems.append("test_file must be a new file such as tests/test_promo.py")
    if not plan["browser_check"].strip():
        problems.append("browser_check must say what to check in the browser")
    return problems


def plan_ticket(ticket_text):
    """The plan for a ticket, checked in code; sent back with its problems up to SEND_BACKS times."""
    messages = [{"role": "system", "content": PLAN_PROMPT},
                {"role": "user", "content": f"Repository map:\n{build_map()}\n\nThe ticket:\n{ticket_text}"}]
    tokens = 0
    for attempt in range(SEND_BACKS + 1):
        response = call_model(messages, response_format=PLAN_FORMAT)
        tokens += response.usage.total_tokens
        plan = json.loads(response.choices[0].message.content)
        problems = check_plan(plan, ticket_text)
        print(f"[plan {attempt + 1}] {len(plan['tasks'])} tasks on {plan['branch']}; problems: {problems or 'none'}")
        if not problems:
            return {**plan, "tokens": tokens}
        messages += [{"role": "assistant", "content": response.choices[0].message.content},
                     {"role": "user", "content": "Fix these problems and send the whole plan again: " + "; ".join(problems)}]
    return {**plan, "tokens": tokens, "problems": problems}


if __name__ == "__main__":
    number = int(sys.argv[1])
    plan = plan_ticket((run_dir(number) / "ticket.txt").read_text())
    save(number, "plan", plan)
    print(json.dumps(plan, indent=2, ensure_ascii=False))
