"""Session 10: the MCP server. It exposes the team (the Week 2 Scrum Master, Week 1 Mini Claude Code and the
Week 3 Bug-Hunting Squad) as tools that any MCP client can call; the Release Engineer is one such client.
Each tool runs one team member as its own program, which leaves its result in runs/<ticket>/ for the next
stage, then posts the stage's status on the ticket and returns it.
Started by the Release Engineer over stdio: python mcp_server.py (stdout is the MCP connection, so team
members write their traces to runs/<ticket>/<member>.log, never to stdout)."""
import os
import subprocess
import sys

from mcp.server.mcpserver import MCPServer

import defences  # session 11 (starter)
import github_tools
from app_repo import APP_DIR, HERE, git, load, run_dir

server = MCPServer("release-team", instructions="The release team: plan, build, test and review a ticket, "
                                               "then open its pull request and fetch its preview link.")


def run_member(ticket, member):
    """Run one team member (python -m team.<member> <ticket>) and wait for it; its trace goes to its log."""
    with open(run_dir(ticket) / f"{member}.log", "a") as log:
        subprocess.run([sys.executable, "-u", "-m", f"team.{member}", str(ticket)], cwd=HERE, env=os.environ,
                       stdout=log, stderr=subprocess.STDOUT)


def report(ticket, status):
    """Post a stage's status on the ticket, and return it to the Release Engineer."""
    github_tools.add_comment(ticket, status)
    return status


@server.tool()
def plan_ticket(ticket: int) -> str:
    """Stage 2, the Scrum Master: plan the ticket as 1 to 3 tasks in build order, each with acceptance criteria
    and the files it changes. Posts the plan's status on the ticket."""
    if load(ticket, "plan") is not None or (run_dir(ticket) / "ticket.txt").exists():
        # ticket.txt also records an attempted plan whose member crashed before writing plan.json.
        return f"Error: ticket #{ticket} is already planned. A person must clear runs/{ticket} to start again."
    issue = github_tools.get_issue(ticket)
    # session 10: (run_dir(ticket) / "ticket.txt").write_text(f"{issue['title']}\n\n{issue['body']}")
    (run_dir(ticket) / "ticket.txt").write_text(defences.ticket_as_data(issue))  # session 11
    run_member(ticket, "planner")
    plan = load(ticket, "plan")
    if plan is None or plan.get("problems"):
        return report(ticket, "not planned · the plan did not pass its checks")
    steps = "\n".join(f"{n}. {task['title']}" for n, task in enumerate(plan["tasks"], start=1))
    return report(ticket, f"planned · {len(plan['tasks'])} tickets · build order set\n{steps}")


@server.tool()
def build(ticket: int) -> str:
    """Stage 3, Mini Claude Code: build the planned ticket on its own branch, tests first, until every test
    passes. Needs plan_ticket first. Posts the build's status on the ticket."""
    plan = load(ticket, "plan")
    if plan is None:
        return "Error: plan the ticket first."
    if plan.get("problems"):                     # without this, a plan that failed its checks was built
        return f"Error: the plan for ticket #{ticket} did not pass its checks. A person must clear runs/{ticket} to start again."
    run_member(ticket, "builder")
    result = load(ticket, "build")
    if result["status"] != "built":
        return report(ticket, f"not built · {result['summary']}")
    return report(ticket, f"built on {result['branch']} · {result['tests_passed']} tests pass")


@server.tool()
def test_and_review(ticket: int) -> str:
    """Stage 4, the Bug-Hunting Squad: the tester checks the feature in a real browser, a bug that reproduces
    goes to the fixer, and the reviewer checks the branch and gives a verdict. Needs build first."""
    if (load(ticket, "build") or {}).get("status") != "built":
        return "Error: build the ticket first."
    run_member(ticket, "squad")
    result = load(ticket, "squad")
    bugs = f"{result['bugs']} bug{'s' * (result['bugs'] != 1)} found"
    fixed = " · fixed" if result["fixed"] else (" · not fixed" if result["bugs"] else "")
    verdict = "accepted" if result["verdict"] == "accept" else f"rejected: {'; '.join(result['reasons'])}"
    return report(ticket, f"{bugs}{fixed} · {verdict}")


@server.tool()
def open_pull_request(ticket: int) -> str:
    """Stage 5: push the ticket's branch and open a pull request into main, for the lead to review. Only an
    accepted branch can be opened. Merging is the lead's decision, never the pipeline's."""
    plan, squad = load(ticket, "plan"), load(ticket, "squad")
    if (squad or {}).get("verdict") != "accept":
        return "Error: only a branch the reviewer accepted can be opened as a pull request."
    body = (f"Closes #{ticket}\n\nBuilt by the release team. The stages and their evidence are on the ticket. "
            "A person approves the merge.")
    number, link = github_tools.open_pull_request(plan["branch"], plan["title"], body)
    return f"pull request opened: {link}"


@server.tool()
def preview_link(ticket: int) -> str:
    """Stage 5: the preview link Vercel made for the ticket's pull request (it can take a minute or two).
    Posts 'preview link posted · waiting for you' on the ticket."""
    plan = load(ticket, "plan")
    if github_tools.local():
        link = (f"on this laptop: in {APP_DIR}, run git switch {plan['branch']} and uvicorn app.main:app, "
                "then open http://127.0.0.1:8000")
    else:
        link = github_tools.preview_link(git("rev-parse", plan["branch"]))
    return report(ticket, f"preview link posted · waiting for you\n{link}")


# session 10: @server.tool()
# session 10: def post_status(ticket: int, text: str) -> str:
# session 10:     """Post a comment on the ticket."""
# session 10:     github_tools.add_comment(ticket, text)
# session 10:     return "posted"


if __name__ == "__main__":
    server.run()
