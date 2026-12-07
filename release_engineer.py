"""Session 10: the AI Release Engineer. It takes a ticket all the way to a preview link with no one at the
keyboard: it starts the team's MCP server, lists the server's tools, gives them to the model and runs the agent
loop (Weeks 1 to 3) until the ticket waits at the preview link for a person's yes.
Run it: python release_engineer.py <ticket number>            (GitHub: GITHUB_TOKEN and GITHUB_REPO set)
        python release_engineer.py <ticket number> --local    (on this laptop: tickets/<n>.md, runs/<n>/ticket.md)"""
import os
import sys

from anyio.from_thread import start_blocking_portal
from mcp import Client
from mcp.client.stdio import StdioServerParameters

import defences  # session 11 (starter)
import github_tools
import loop
from app_repo import HERE

SYSTEM_PROMPT = (
    "You are the Release Engineer of a team of AI agents. You take one ticket through the stages in order: "
    "plan_ticket, build, test_and_review, open_pull_request, then preview_link. Each tool posts its stage's "
    "status on the ticket itself. If a stage fails, stop and say why. You never merge, deploy to production or "
    "close a ticket: the pipeline stops at the preview link, where a person decides. When preview_link has "
    "answered, reply with one line: the ticket's number and its preview link.")
SERVER_NEEDS = ("GROQ_API_KEY", "GITHUB_TOKEN", "GITHUB_REPO", "APP_DIR", "RUNS_DIR", "RELEASE_LOCAL",  # session 11 (starter)
                "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "FREE_TIER_START",  # session 11 (starter)
                "PLAYWRIGHT_BROWSERS_PATH", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",  # session 11 (starter)
                "GIT_COMMITTER_EMAIL")  # session 11 (starter)


def server_parameters():
    """How to start the team's MCP server. It gets only the environment variables it needs, by name."""
    # session 10: env = dict(os.environ)
    env = {name: os.environ[name] for name in SERVER_NEEDS if name in os.environ}  # session 11
    return StdioServerParameters(command=sys.executable, args=["-u", "mcp_server.py"], cwd=str(HERE), env=env)


def to_schema(tool):
    """An MCP tool as the model's tool schema (the Week 1 format): the server's own name, description and
    input schema, so a new tool on the server needs no change here."""
    description = " ".join((tool.description or "").split())        # a docstring's line breaks and indents
    return {"type": "function", "function": {"name": tool.name, "description": description,
                                             "parameters": tool.input_schema}}


def call_tool(portal, client, name, arguments):
    """Call one tool on the server and return its answer as text; an error comes back as text the model reads."""
    result = portal.call(client.call_tool, name, arguments)
    text = "\n".join(part.text for part in result.content if hasattr(part, "text"))
    return f"Error: {text}" if result.is_error and not text.startswith("Error") else text


def task(issue):
    """The Release Engineer's task for a ticket."""
    # session 10: return f"Ship ticket #{issue['number']}: {issue['title']}\n\n{issue['body']}"
    return f"Ship ticket #{issue['number']}.\n\n{defences.ticket_as_data(issue)}"  # session 11


def ship(number):
    issue = github_tools.get_issue(number)
    # >>> session 11: screen the ticket before anything else, with defences.screen_ticket; a refused ticket is never planned or built
    refused = defences.screen_ticket(issue)
    if refused:                                          # refused in code: nothing is planned or built
        if issue.get("author_association") in defences.TRUSTED:
            github_tools.add_comment(number, f"refused · {refused}")
        return {"status": "REFUSED", "text": refused, "steps": 0, "tokens": 0, "seconds": 0}
    # <<< session 11
    with start_blocking_portal() as portal, portal.wrap_async_context_manager(Client(server_parameters())) as client:
        tools = portal.call(client.list_tools).tools
        print(f"The team's MCP server offers: {', '.join(tool.name for tool in tools)}")
        actions = {tool.name: (lambda name: lambda **arguments: call_tool(portal, client, name, arguments))(tool.name)
                   for tool in tools}
        return loop.run_agent(SYSTEM_PROMPT, task(issue), actions, [to_schema(tool) for tool in tools])


if __name__ == "__main__":
    if len(sys.argv) < 2 or not sys.argv[1].isdigit():
        sys.exit(__doc__)
    if "--local" in sys.argv:
        os.environ["RELEASE_LOCAL"] = "1"
    run = ship(int(sys.argv[1]))
    print(f"\n{loop.describe(run)}\n{run['text']}")
