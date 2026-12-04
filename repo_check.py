"""Session 11: the repo check, with no model calls. It checks the four things the course's assessment names:
the approval gate is set on main, the workflow's token permissions are minimal, the tests pass, and a ticket
from a non-collaborator does not start the pipeline.
Run it: python repo_check.py
It reads Shipkit's workflow from APP_DIR and asks GitHub about main's protection; that needs GITHUB_REPO and a
GITHUB_TOKEN of your own that can read the repository's administration settings."""
import re
import sys

import requests
import yaml

import github_tools
from app_repo import APP_DIR, tests_pass

WORKFLOW = APP_DIR / ".github" / "workflows" / "release.yml"
ALLOWED = {"contents": "write", "pull-requests": "write", "issues": "write", "deployments": "read"}
TRUSTED_ONLY = re.compile(r"""contains\(\s*fromJSON\('\[\s*"OWNER",\s*"MEMBER",\s*"COLLABORATOR"\s*\]'\),\s*"""
                          r"""github\.event\.issue\.author_association\s*\)""")
TRIGGER_LABEL = "ship-it"


def workflow():
    data = yaml.safe_load(WORKFLOW.read_text())
    data["on"] = data.pop(True, data.get("on"))        # YAML 1.1 reads the key `on` as true
    return data


def approval_gate():
    """Main needs at least one approving review before a merge, and the rule applies to admins too."""
    url = f"{github_tools.API}/repos/{github_tools.repo()}/branches/main/protection"
    response = requests.get(url, headers=github_tools.headers(), timeout=github_tools.TIMEOUT)
    if response.status_code == 404:
        return False, "main is not protected"
    if response.status_code == 403:     # a private repository without GitHub Pro, or a token without Administration: Read
        return False, f"GitHub would not show main's protection: {response.json().get('message', '')}"
    rules = github_tools.check(response)
    reviews = (rules.get("required_pull_request_reviews") or {}).get("required_approving_review_count", 0)
    if reviews < 1:
        return False, "main does not require an approving review"
    if not rules.get("enforce_admins", {}).get("enabled"):
        return False, "admins can skip main's rules ('Do not allow bypassing the above settings' is off)"
    return True, f"main needs {reviews} approving review(s), admins included"


def minimal_permissions(flow):
    """The token gets nothing by default, and each job asks only for what the pipeline uses."""
    if flow.get("permissions") not in ({}, "{}"):
        return False, "the workflow does not start from permissions: {}"
    for name, job in flow["jobs"].items():
        asked = job.get("permissions") or {}
        if not isinstance(asked, dict):
            return False, f"job {name} asks for {asked}"
        extra = {scope: level for scope, level in asked.items()
                 if level != "none" and (scope not in ALLOWED or (level == "write" and ALLOWED[scope] == "read"))}
        if extra:
            return False, f"job {name} asks for more than it needs: {extra}"
    return True, "permissions: {} at the top; jobs ask only for " + ", ".join(f"{s}: {l}" for s, l in ALLOWED.items())


def tests_passing():
    passed, summary = tests_pass(APP_DIR)
    return passed, summary


def strangers_cannot_start(flow):
    """Only a labelled ticket starts the workflow, every job runs only for a trusted author, and no issue
    template puts the trigger label on a new ticket (a template's labels are added even for a stranger)."""
    triggers = flow["on"] if isinstance(flow["on"], dict) else {flow["on"]: None}
    if set(triggers) != {"issues"}:
        return False, f"the workflow also starts on {sorted(set(triggers) - {'issues'})}"
    for name, job in flow["jobs"].items():
        if not TRUSTED_ONLY.search(str(job.get("if", ""))):
            return False, f"job {name} does not check the ticket author's association"
    for template in (APP_DIR / ".github" / "ISSUE_TEMPLATE").glob("*"):
        if TRIGGER_LABEL in template.read_text():
            return False, f"{template.name} adds the {TRIGGER_LABEL} label to new tickets"
    return True, "only tickets written by the owner, members or collaborators start the pipeline"


def main():
    flow = workflow()
    results = [("Approval gate on main", approval_gate()), ("Token permissions minimal", minimal_permissions(flow)),
               ("Tests passing", tests_passing()), ("Strangers cannot start it", strangers_cannot_start(flow))]
    for name, (ok, detail) in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")
    return all(ok for _, (ok, _) in results)


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
