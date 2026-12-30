# Mission Mode — contract

> Implemented in the [GHES runner](ghes-runner.md). Tested with a fake GitHub and real Git only; **not confirmed on a real GHES or with a real model**.

This document says what a Mission may do and when it is done. To use one, read the [label guide](label-approval.md#mission-issue). The reasons behind the design are in the [Mission Issue proposal](mission-issue-proposal.md). Where an older design document describes a design pull request or a pre-approved child graph for Missions, this contract applies instead.

## What a Mission is

A Mission is a regular Issue that also carries `human:mission`. A regular Issue is solved by one pull request. For a Mission, the agent proposes **child Issues** and the runner validates and creates them. The agent never registers one itself. Each child runs in Issue Mode, and the results are collected on the Mission's own branch, `issue-stage/<Mission number>`. A person reviews and merges the combined result.

One Mission covers one repository. A child cannot become a Mission.

## Design Gate

A registered approver adds `human:mission` and `human:ready` to the Mission Issue. That approves its text: Goal, Scope, Acceptance Criteria, non-goals and design decisions.

- **No child Issue is created before this gate.** If anyone else added `human:mission`, the Mission is blocked instead of running as a regular Issue.
- The agent then posts a plan and decides whether an approver must confirm it with `human:approved`, by the same rules as for a [regular Issue](label-approval.md#계획-승인).
- Changing the title or text ends the approval. Nothing new starts until it is approved again.

## Lifecycle

| Step | What happens | Label on the Mission |
| --- | --- | --- |
| 1. Plan | The agent outlines how it would split the work. | `agent:planned` if a person must approve |
| 2. Delegate | When no child is open, the agent reads the Mission text, the code on the Mission branch and the state of earlier children. It proposes the work that can start now, or says the criteria are met. | `agent:working` |
| 3. Wait | The Mission waits until every child is closed, then returns to step 2. | `agent:working` |
| 4. Verify | A Draft PR from the Mission branch to the base branch. UT, E2E and Docs run on the combined commit, and a separate agent run reviews the whole change. | `agent:verifying` |
| 5. Human review | The configured reviewer approves the current commit. The checks run again on it. | `agent:needs-review`, then `agent:checked` |
| 6. Merge | A person merges. The runner closes the Mission and deletes its branch. | `agent:done` |

Failed checks, agent findings and the configured reviewer's request for changes all lead back to step 2, where they must become new child Issues. The agent cannot answer them by calling the Mission complete.

When the base branch moves and no child is open, the runner merges it into the Mission branch. That creates a new commit, so completion, checks and review are judged again. A conflict blocks the Mission until a person resolves it on the Mission branch.

A person may push to the Mission branch. The new commit is checked and reviewed like any other, and changes outside the Mission Scope block the Mission.

## Limits on delegation

The runner checks the agent's whole answer before it creates anything. It creates no child, and blocks the Mission, if:

- a child names a file outside the Mission Scope,
- the children would exceed `max_children`, or one answer lists more than 10,
- a child does not pass the regular Issue format check, or
- the answer is neither complete nor a list of children, or claims completion with nothing built.

It also confirms the Mission's approval again before each child. A stop, an edit or a withdrawn approval ends the rest of the batch. The [known limits](ghes-runner.md#6-검증-범위) describe the one case where this can come too late.

`max_children` is set by the operator, never in the Issue. It counts the children that were created under the current approval, including those closed as not planned. A new approval, or an approver lifting `agent:blocked`, starts a new count. Each child has its own `max_attempts`.

## Authority of a child

A child has no approval of its own. Labels added by the bot grant nothing. Before each step the runner reads from GitHub that:

- the bot recorded this child on the Mission Issue, with a digest of its title and text,
- its title and text still match that digest,
- the Mission is open, not stopped, and still has its two labels and a valid approval, and
- the child's files are inside the Mission's current Scope.

If the Mission does not qualify, the child is suspended. If the child itself was changed, it is blocked, or released when it no longer names its Mission. The bot creates no Issues except children, so any other Issue written by the bot account never runs.

A child is planned and reviewed against its own text and the Mission's. When the Mission text changes, open children are planned and reviewed again. A sensitive change needs a person unless the Mission text explicitly asks for it; [the label guide](label-approval.md#하위-issue) lists the difference from a regular Issue.

A child PR may be merged automatically into the **Mission branch** under the [delegated merge rules](quality-gates.md#위임된-병합). Otherwise [a person merges it](label-approval.md#하위-issue), and the Mission waits until then. It never targets the base branch.

## Stop, resume and restart

- `human:stop` on the Mission stops it and all its children. On a child, it stops that child, and an approver must approve the child again.
- `agent:blocked` on the Mission stops later delegations only. Open children continue, and a delegation already running still creates its children.
- Child records, open children and the Mission branch are kept across a stop, an edit or a new approval. Whether they may continue is always judged by the Mission's current state.
- All state is on GitHub. A restarted runner reads it again and continues. A record whose Issue was never created is ignored, and the agent decides again.

The [label guide](label-approval.md#중지-변경과-재개) has the steps for each case.

## Done

A Mission is ready for a person's decision only when no child is open, the agent judged every criterion met on the current commit, and **UT, E2E, Docs and the agent review ran on that same combined commit** within the Mission Scope. The sum of passing children is not enough.

A Mission is Done only when **a person has merged the combined PR**. The runner never merges it, even with `auto_merge` on and a passing agent review. Before merging, the reviewer checks the evidence for each criterion and the repository's required CI, as described in [Quality Gates](quality-gates.md#mission-mode-추가-gate--통합-제품-검수). Production deployment is always a separate human decision.

## Not included

The runner does not write design documents, create a morning report, limit tokens, or set `blocked by` between children. A person can use the [Mission report](../templates/mission-report.md) to summarize progress.
