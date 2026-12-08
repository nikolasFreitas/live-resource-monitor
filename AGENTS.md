# Instructions for AI assistants

Before planning or making a change, read
[`harness/architecture/index.md`](harness/architecture/index.md).

It maps your task to the few documents to read, the files to edit, the rules that must not break
and how to verify the result.

- For the commands an assistant may run and the cautions that apply, see [assistant setup](harness/architecture/assistant-setup.md).
- Never loosen a rule in `harness/architecture/constraints.md` without the owner's explicit decision.
- If your change makes a document wrong, fix that document in the same change.
- Write and review code by the layers, rules and review checklist in [code structure](harness/architecture/code-structure.md).
- Say what you could not verify.
- Pick tickets by the [work plan](harness/architecture/work-plan.md). Never start one whose GitHub issue status is
  In progress or In review, and keep the status true as you go ([issue status](harness/architecture/issue-status.md)).
