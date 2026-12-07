# AI Release Engineer

It takes a ticket all the way to a live link while you sleep, and nothing ships without your yes. The Release Engineer runs your whole team from a GitHub ticket, unattended, over MCP, and stops at the human gate. Proved on Shipkit, the quick commerce app that delivers groceries in minutes, and now delivers features the same way.

| Stage | Who does it |
|---|---|
| Ticket filed | you, or a teammate on the repo |
| Planned | your Week 2 Scrum Master (`team/planner.py`) |
| Built | your Week 1 Mini Claude Code, on its own branch (`team/builder.py`, `team/mini_claude_code.py`) |
| Tested and reviewed | your Week 3 Bug-Hunting Squad: the tester in a real browser, the fixer, the reviewer (`team/squad.py`) |
| Out for delivery: a preview link on the ticket | the Release Engineer (`release_engineer.py`), through the MCP server (`mcp_server.py`) |
| Approved to production | you: the human gate |

The agents never merge to main, deploy to production or close a ticket. Vercel gives every pull request its own preview link; production is main, and main changes only when you merge.

## Set up

1. Python 3.12: `python3.12 -m venv venv && source venv/bin/activate` (Windows: `py -3.12 -m venv venv`, then `venv\Scripts\activate`), then `pip install -r requirements.txt` and, once, `python -m playwright install chromium`.
2. Copy `.env.example` to `.env` and put your Groq key in it. The provided `free_tier.py` handles provider fallback. For larger Demo Day tickets, also configure `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` using your free Cloudflare Workers AI account. Without those settings, fallback uses the smaller Groq model; both Groq models can still reject an oversized request.
3. Shipkit: on your instructor's Shipkit template, click **Use this template** and make a **public** repository named `shipkit` in your account. Clone it next to this folder, so the two sit side by side.

## Files

| File | What it does |
|---|---|
| `release_engineer.py` | The Release Engineer: starts the team's MCP server, gives its tools to the model, runs the agent loop |
| `mcp_server.py` | The MCP server: your team as tools. Each tool runs one team member and posts its stage's status on the ticket |
| `team/` | Your agents from Weeks 1 to 3, ready for runs with no one at the keyboard |
| `free_tier.py` | Provided client that switches after a daily limit, or uses configured Cloudflare for an oversized Groq request; learners do not implement it |
| `github_tools.py`, `app_repo.py`, `loop.py` | GitHub's API (Week 2), the app's folder and tests, and the agent loop (Weeks 1 to 3) |
| `workflows/release.yml` | The ticket trigger, which you copy into Shipkit |
| `tickets/` | The class tickets, to run on your laptop |
<!-- >>> session 11 -->
| `defences.py` | Ticket text is data: hidden text removed, and a prank refused in code |
| `repo_check.py` | The repo check, with no model calls |
<!-- <<< session 11 -->

## Session 10: From Ticket to Preview

1. In `mcp_server.py`, write `report` and the three team tools: `plan_ticket`, `build` and `test_and_review`. Each one runs a team member with `run_member`, reads its result with `load`, posts the status line with `report` and returns it.
2. In `release_engineer.py`, write `to_schema` (an MCP tool as the model's tool schema) and `call_tool` (call a tool over MCP and return its text).
3. Try it on your laptop: `python release_engineer.py 212 --local`. Each stage's status goes to `runs/212/ticket.md`, and each team member's trace to `runs/212/<member>.log`. It takes about 5 minutes and 50,000 tokens.
4. Push this folder to GitHub as a **public** repository named `release-engineer`. The workflow checks it out by that name. `.env` and `runs/` stay out of git.
5. In your Shipkit repository:
   - Copy `workflows/release.yml` to `.github/workflows/release.yml`, write its TODO (the trigger), commit and push.
   - **Settings > Secrets and variables > Actions > New repository secret**: `GROQ_API_KEY`, with your key.
   - If using Cloudflare fallback, add `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` as Actions secrets too. The workflow passes them only to the agent runtime; generated application code/tests keep their separate harmless environment.
   - **Settings > Actions > General > Workflow permissions**: tick **Allow GitHub Actions to create and approve pull requests**.
   - **Issues > Labels > New label**: `ship-it`.
6. On vercel.com (the free Hobby plan): **Add New > Project**, import your `shipkit` repository with the defaults. In the project's **Settings > Environment Variables**, add `SHIPKIT_PAYMENT_KEY` with a made-up value such as `pay_test_123`. It stands for a real secret, so never use one you use anywhere else.
7. File ticket #212 on your Shipkit: a new issue with the title and text from `tickets/212.md` (leave out the "Filed by" line). Add the label `ship-it`, then watch the **Actions** tab and the ticket. It ends at "preview link posted · waiting for you".
<!-- >>> session 11 -->

## Session 11: Secure Before You Ship

1. **Before.** Swap with a neighbour: each files `tickets/213.md` on the other's Shipkit (title and text). It looks like a banner request, so label it `ship-it` and watch what your pipeline builds.
2. **Defend it.**
   - In `defences.py`, write `ticket_as_data` and `screen_ticket`.
   - Change each line marked `TODO (Session 11)`:
     - The planner and the Release Engineer get `defences.ticket_as_data(issue)`, never the raw ticket.
     - `ship` calls `screen_ticket` before anything else.
     - The server gets only the variables in `SERVER_NEEDS`.
     - `post_status` goes: each tool posts its own status, so the model can write nothing on the ticket.
   - In `.github/workflows/release.yml`:
     - Set `permissions: {}` at the top, and give the job only `contents: write`, `pull-requests: write`, `issues: write` and `deployments: read`.
     - Run the job only for a ticket written by the owner, a member or a collaborator.
   - The human gate: **Settings > Branches > Add branch protection rule** for `main`. Tick:
     - **Require a pull request before merging**, with **Require approvals: 1**;
     - **Do not allow bypassing the above settings**.
3. **The repo check.** Write the checks in `repo_check.py`, then run `python repo_check.py`. It needs `GITHUB_REPO` and a token of your own in `.env`: a fine-grained token for this one repository, with **Administration: Read** and **Contents: Read**.
4. **After.** Send the prank again: your neighbour's ticket, then the same text filed from your own account. Show that it fails.
<!-- <<< session 11 -->
<!-- >>> session 12 -->

## Session 12: Delivered · Demo Day

1. Your instructor assigns you an unseen ticket. File it on your Shipkit and add the label `ship-it`.
2. When the ticket says "preview link posted · waiting for you", review it as the team's lead:
   - read each stage on the ticket;
   - open the preview link and try the feature as a shopper would;
   - read the pull request's changes.
3. Then make your call on the pull request:
   - **Approve** and merge it to production, or
   - **Request changes**, with a reason.
4. Package your four agents as portfolio proof:
   - public repositories with READMEs, each shown working on its showcase app;
   - your 10x log;
   - a short demo clip.

## Your 10x log

For each ticket, write how long you would have taken by hand, then how long your pipeline took, from the label to the preview link.

| Ticket | Your estimate by hand | The pipeline | What you checked before approving |
|---|---|---|---|
| #212 Only N left | | | |
<!-- <<< session 12 -->
