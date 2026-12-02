# Issue status

Each ticket is a GitHub issue. Its **GitHub issue status** says where the work stands. That status is the only
record of it: do not copy it into files, issue text or labels.

## What each status means
| Status | Meaning here | Set it when |
|---|---|---|
| Backlog | Not picked up | Default. Set it again if the work is put back |
| Todo | Reserved for approved work, not started | The work that includes this ticket is approved. Take it only if that work is yours |
| In progress | Being built or fixed | Someone starts building it, or starts a fix after a review |
| In review | Built, now being checked | QA or review starts, or its pull request opens |
| Done | Merged into `main`, acceptance criteria checked | After the merge. This closes the issue as completed |
| Not planned | Dropped | Only on the owner's decision |
| Duplicate | Covered by another issue | Only on the owner's decision. GitHub needs the other issue |

There is no "blocked" status. A blocked ticket keeps its status, and the owner is told what blocks it. GitHub
shows what a ticket waits for under **Relationships** on the issue.

## Who updates it, and when
- The session that runs the work (the orchestrator) updates the status. Workers and reviewers do not.
- Update it when the state changes, one ticket at a time. Only tickets actually being worked on move.
- Choose what to work on by the [work plan](work-plan.md). Before you start a ticket, read its status. Never start
  one that is **In progress** or **In review**: another session may be working on it. Take the next one in the plan,
  or ask the owner.
- Claim a ticket by setting **In progress** when you start, before you edit anything.
- When a session stops with work unfinished, leave the status true and say what is left.
- Status changes need no separate approval. Comments, closing an issue by hand and any other change to an issue
  still need the owner's approval.

## Commands
Run these from the project folder with the GitHub CLI signed in. `gh` fills in `{owner}` and `{repo}`. Replace
`<number>` with the issue number.

Read:

    gh api "repos/{owner}/{repo}/issues/<number>" --jq .status.name

Set (the value is one of the names in the table, written exactly so):

    gh api --method PATCH "repos/{owner}/{repo}/issues/<number>" -f "status=In progress" --jq .status.name

The command prints the status after the change. Check that it is the one you asked for: GitHub may ignore a status
without an error, for example without write access. If the CLI is not signed in or the status does not change, say
so in your report. Do not use labels or comments in its place.

## What GitHub changes by itself
- Linking a draft pull request moves its issues to **In progress**. Marking it ready, or linking an open pull
  request, moves them to **In review**.
- Assigning a person moves an issue to **Todo**, and assigning an agent to **In progress**. So do not assign
  someone to a ticket that is further along.
- A pull request that closes issues (`Closes #<number>`) closes them when it is merged. Read each status after the
  merge and set **Done** if it differs.

## Limits
Issue statuses are a GitHub public preview, announced on 2026-11-23, and may change. The GitHub CLI has no flag
for them yet, hence the `gh api` commands. If a project has a status field with the same value names, GitHub keeps
the two in step.
