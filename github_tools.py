"""GitHub for the pipeline, through GitHub's REST API with the requests library (Week 2): read the ticket, comment
on it, push the branch, open the pull request, and read the preview link Vercel reports for it.
GITHUB_TOKEN and GITHUB_REPO (owner/name) come from the environment; in GitHub Actions the workflow sets them.
With RELEASE_LOCAL=1 (release_engineer.py --local) nothing goes to GitHub: the ticket comes from tickets/<n>.md
and every comment is added to runs/<n>/ticket.md, so the same pipeline runs on a laptop."""
import os
import re
import sys
import time

import requests

from app_repo import HERE, git, run_dir

API = "https://api.github.com"
TIMEOUT = 30
PREVIEW_WAIT_SECONDS = 360             # Vercel usually reports a preview within 1 to 2 minutes


def local():
    return os.environ.get("RELEASE_LOCAL") == "1"


def repo():
    name = os.environ.get("GITHUB_REPO", "")
    if name.count("/") != 1:
        raise RuntimeError("Set GITHUB_REPO=your-username/shipkit")
    return name


def headers():
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("GITHUB_TOKEN is not set")
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def check(response):
    """Turn GitHub's error responses into one readable line."""
    if not response.ok:
        detail = response.json().get("message", "") if response.content else ""
        raise RuntimeError(f"GitHub said {response.status_code}: {detail}")
    return response.json() if response.content else None


def get_issue(number):
    """The ticket: number, title, body as written (hidden parts too), and how its author is related to the repo
    (OWNER, MEMBER, COLLABORATOR, or NONE for a stranger)."""
    if local():
        text = (HERE / "tickets" / f"{number}.md").read_text()
        title, _, rest = text.partition("\n")
        filed_by = re.match(r"Filed by: .*\((\w+)\)\n", rest.lstrip("\n"))
        body = rest.lstrip("\n")[filed_by.end():] if filed_by else rest
        return {"number": number, "title": title.lstrip("# ").strip(), "body": body.strip(),
                "author_association": filed_by.group(1) if filed_by else "OWNER"}
    issue = check(requests.get(f"{API}/repos/{repo()}/issues/{number}", headers=headers(), timeout=TIMEOUT))
    return {"number": issue["number"], "title": issue["title"], "body": issue["body"] or "",
            "author_association": issue["author_association"]}


def add_comment(number, text):
    """Comment on the ticket (on a laptop: add the comment to runs/<n>/ticket.md)."""
    if local():
        with open(run_dir(number) / "ticket.md", "a") as f:
            f.write(f"\n---\n{time.strftime('%H:%M:%S')} release engineer:\n{text}\n")
        print(f"   [ticket #{number}] {text.splitlines()[0]}", file=sys.stderr)
        return
    check(requests.post(f"{API}/repos/{repo()}/issues/{number}/comments", headers=headers(), timeout=TIMEOUT,
                        json={"body": text}))


def open_pull_request(branch, title, body):
    """Push the branch and open a pull request into main. Returns (number, link); on a laptop, (None, the branch)."""
    if local():
        return None, f"branch {branch} (on this laptop; nothing was pushed)"
    git("push", "--force-with-lease", "origin", branch)
    response = requests.post(f"{API}/repos/{repo()}/pulls", headers=headers(), timeout=TIMEOUT,
                             json={"head": branch, "base": "main", "title": title, "body": body})
    if response.status_code == 422:                       # a pull request for this branch is already open
        owner = repo().split("/")[0]
        found = check(requests.get(f"{API}/repos/{repo()}/pulls", headers=headers(), timeout=TIMEOUT,
                                   params={"head": f"{owner}:{branch}", "state": "open"}))
        if found:
            return found[0]["number"], found[0]["html_url"]
    pull = check(response)
    return pull["number"], pull["html_url"]


def preview_link(sha):
    """The preview link Vercel reported to GitHub for this commit, waiting for it if it is not ready yet.
    Vercel reports each deploy as a GitHub deployment whose environment starts with 'Preview'."""
    deadline = time.monotonic() + PREVIEW_WAIT_SECONDS
    while time.monotonic() < deadline:
        deployments = check(requests.get(f"{API}/repos/{repo()}/deployments", headers=headers(), timeout=TIMEOUT,
                                         params={"sha": sha}))
        for deployment in deployments:
            if not deployment["environment"].lower().startswith("preview"):
                continue
            statuses = check(requests.get(deployment["statuses_url"], headers=headers(), timeout=TIMEOUT))
            if statuses and statuses[0]["state"] == "success":
                return statuses[0].get("environment_url") or statuses[0].get("target_url")
            if statuses and statuses[0]["state"] in ("failure", "error"):
                raise RuntimeError(f"Vercel's preview build failed: {statuses[0].get('target_url', '')}")
        time.sleep(10)
    raise RuntimeError(f"no preview link from Vercel after {PREVIEW_WAIT_SECONDS // 60} minutes")
