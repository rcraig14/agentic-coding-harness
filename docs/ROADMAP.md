# Roadmap

> **Status:** Draft. This breaks the [vision](VISION.md) into smaller units of work. Each numbered item is roughly one independently deployable story; some (notably 5 and 13) may need splitting further once we look at them closely.

## Approach

- **Thin end-to-end slices.** Each milestone leaves something usable behind.
- **Follow the lifecycle.** We build stages in the same order work flows through them: requirements, feasibility, breakdown, execution, acceptance.
- **Milestones are sequential; work inside them is parallel.** See [Parallel tracks](#parallel-tracks).

## Milestones

### M0: Foundations

1. **Data model and API.** DynamoDB tables and an API for projects, repos, work items, stages and stage history. Everything else depends on this, so it goes first.
2. **Tracking board v1.** A board grouped by stage, plus a work item detail page. Items are created by hand for now.

### M1: Idea to locked requirements

The first slice a product user can actually use.

3. **Link chat to work items.** Starting a conversation creates a work item, or attaches to an existing one.
4. **Requirements agent.** Turns the conversation into structured requirements (problem, acceptance criteria, scope). Each draft is saved as a new version.
5. **Gate engine.** A generic, backend-enforced sign-off service: approver rules (stage × feature or bug), approve/reject with comments, sending rejected work back to the earlier stage, and the audit trail. Built once and reused by every later stage.
6. **Requirements gate UI.** Review a requirements version, then approve or reject it.

### M2: Feasibility

7. **Read-only repo tools.** Git app integration plus search/read/list tools for agents behind AgentCore Gateway, with an access policy that keeps them read-only.
8. **Feasibility agent and gate.** The agent writes the feasibility report; the gate engine handles sign-off.

### M3: Story breakdown

9. **Story model and breakdown agent.** Stories with acceptance criteria, plus the dependencies that decide which can run in parallel and which must run in order.
10. **Breakdown gate and story view.** The developer signs off here; this is the hand-off to implementation.

### M4: Execution

The riskiest milestone, so it is split the finest.

11. **.NET execution environment spike.** Check out, build, run and test a real .NET app in an isolated environment. Start early (see [Risks](#risks-and-notes)).
12. **Write tools.** Branch, commit and open PRs, unlocked only once the breakdown is signed off.
13. **Implementation agent, single story.** Builds the story in the execution environment and opens a PR. A webhook reports PR approval back to the harness as the story sign-off.
14. **Project workflow config.** Each project defines its build, test and deploy steps and what counts as a healthy deploy. Health status is reported back to the harness.
15. **Sequential story orchestration.** The next story starts only after the previous one deploys healthy. Parallel execution stays deferred (see [Deferred decisions](VISION.md#deferred-decisions)).

### M5: Close the loop

16. **Acceptance gate, done state, and a shorter path for bugs.** Bugs get a lighter requirements template and often a single story.

## Parallel tracks

Once item 1 is done, four tracks can run side by side:

| Track | Items |
|---|---|
| Agents and chat | 3 → 4 → 8 → 9 → 13 |
| Gate engine and UI | 2 → 5 → 6 → 10 → 16 |
| Repo tools | 7 → 12 |
| Execution | 11 → 14 → 15 |

## Risks and notes

- **Do the .NET environment spike (item 11) early.** It is the biggest unknown and nothing in M0–M3 depends on it. If it turns out to be hard, we want to know before M4.
- **Build the gate engine once, generically.** Building it per stage would let the five gates drift apart and make enforcement inconsistent.
- **Use the harness on itself.** Once M3 is done, the harness can plan M4 through its own requirements, feasibility and breakdown stages. That is a good test of whether the stories it produces are the right size.
