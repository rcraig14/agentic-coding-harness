# Vision: An AI-Native Product Development Harness

> **Status:** Draft — direction-setting. This describes where we are taking this harness, not what it does today.

## Summary

We are building on the FAST baseline to create an **agentic harness that tracks and drives development work across the entire SDLC**: from shaping an idea into locked-down requirements, through feasibility checks, to implementation and bug fixing.

Think of it as **a product management tool reimagined for an AI world**. Today, tools like Jira or Linear are passive records that humans fill in. Here, the work item is a living conversation: agents help write it, challenge it, check it against the code, and move it forward, while humans make the decisions.

## Core concepts

### Project

A **Project** is the unit of work the harness points at. A project maps to **one or many repositories**. Agents working on a project can read across all of its repos, so requirements and feasibility checks can account for cross-repo impact (e.g. a frontend repo plus a backend service plus shared infrastructure).

### Project workflow

Each project has a **workflow** that we build and configure as part of the harness. It defines how the project's changes are built, tested and deployed, and **what counts as a healthy deploy** for that project (for example: CI passing, a deployment finishing, health checks or smoke tests in a target environment). Story execution uses this workflow. A sequential story moves on only once the project's workflow reports the previous story's deploy as healthy.

### Work item

A **Work Item** is anything that needs doing: a new feature, an enhancement, or a bug. Each work item carries:

- The conversation(s) that shaped it
- The current requirements (versioned, so we can see how they changed)
- The feasibility assessment
- Its current stage and owner
- The sign-offs it has received (who approved which gate, and when)
- The **user stories** it was broken into during development

### User story

A **User Story** is a small, independently deliverable slice of a work item, created during the story breakdown stage. Each story has its own acceptance criteria, its own branch/PR, and its own status. Stories are sized so that each one can be **reviewed and deployed safely on its own**.

### Participants

- **Product users** — start conversations about what they want, refine and approve requirements.
- **Developers** — can also start work, review feasibility, and take ownership of implementation.
- **Agents** — do the heavy lifting at each stage (drafting requirements, asking clarifying questions, investigating the codebase, assessing feasibility, and eventually implementing).

## The lifecycle

`◆` marks a **human sign-off gate**: the work item cannot move past it until an authorised person approves.

```
 Ideation ─> Requirements ─◆─> Feasibility ─◆─> Story breakdown ─◆─> Story execution ─◆─> Done
   ^             ^               │                                    (per story:
   └─────────────┴─── rejected / needs changes                         build ─◆─> deploy)
```

1. **Ideation** — A developer or product user opens a conversation with an agent about something they want to build or fix. No structure is required up front.
2. **Requirements** — The agent drives the conversation toward **product-level requirements**: the problem, the users affected, the desired behaviour, acceptance criteria, and what is explicitly out of scope. It asks clarifying questions rather than guessing.
   - ◆ **Requirements sign-off** — A human approves and the requirements are **locked** (a versioned snapshot that later stages work against).
3. **Feasibility check** — A separate agent does a sanity check against the project's repos: is this possible, roughly how big is it, which repos and components are affected, and what are the risks or unknowns? It recommends one of:
   - **Feasible** → proceed.
   - **Feasible with changes** → back to requirements with concrete suggestions.
   - **Not feasible** → back to ideation with the reasoning.
   - ◆ **Feasibility sign-off** — A developer reviews the report and accepts it before development starts. The agent's recommendation alone never moves the item.
4. **Story breakdown** — An agent, working with a developer, breaks the large work item into **smaller user stories**. Each story is a thin, independently deployable slice with its own acceptance criteria. The breakdown also sets the **execution plan**:
   - Which stories can run **in parallel** (independent, touching separate areas).
   - Which must run **one at a time** (dependencies, shared schema or migrations, risky changes).
   - The order and any deploy dependencies between them.
   - ◆ **Breakdown sign-off (the developer hand-off)** — A developer reviews and signs off the stories and the execution plan. This is the point where the work "moves to a developer": no implementation agent runs until the developer has approved the plan it will carry out.
5. **Story execution** — Stories are worked according to the plan, either in parallel or one at a time. Each story goes through its own cycle:
   - **Build** — An implementation agent carries out the approved plan for the story on its own branch in the relevant repo(s). It builds, runs and tests the application (see [Execution environment](#execution-environment)) to check its work before asking for review.
   - ◆ **Story sign-off** — Human code review and approval of the PR against the story's acceptance criteria.
   - **Deploy** — The story is merged and deployed on its own. Keeping each deploy small makes it easy to verify and to roll back.
   - A sequential story does not start until the one before it is deployed and the [project workflow](#project-workflow) reports it healthy.
6. **Done** — When all stories are deployed:
   - ◆ **Acceptance sign-off** — Product (for features) or engineering (for bug fixes) confirms the work item meets the locked requirements.

Bugs follow the same path, though ideation and requirements are usually short (reproduce, expected vs. actual behaviour, acceptance criteria), and a small bug may need only a single story.

### Human-in-the-loop gates

Human sign-off is a core requirement, not an optional setting:

- **Gates are hard stops.** An agent may prepare everything needed to pass a gate (a summary, a diff, a recommendation) but cannot approve it or move the item past it.
- **Every sign-off is recorded:** who approved, when, against which version (of the requirements, feasibility report, story plan or PR), and any comments.
- **Changes after sign-off reopen the gate.** If locked requirements change, or a story's scope changes, the affected gate must be signed off again.
- **Rejection is a normal outcome.** A rejected gate sends the item back to the earlier stage with the reviewer's feedback, and the agent picks up from there.
- **Waiting on sign-off is visible.** Items blocked at a gate appear clearly in the tracking view with who they are waiting on.

### Who signs off

The approver depends on the gate and, for some gates, on the type of work:

| Gate | New feature | Bug fix |
|---|---|---|
| Requirements | Product | Engineering |
| Feasibility | Developer | Developer |
| Breakdown (technical plan) | Developer | Developer |
| Story (PR review) | Developer | Developer |
| Acceptance | Product | Engineering |

Technical gates (feasibility, breakdown, story) always need a developer. For requirements and acceptance, the owner follows the work: product owns new features, engineering owns bug fixes.

## Tracking work in progress

A first-class goal is an **easy way to see where everything stands**:

- A board/list view of work items by stage across a project.
- For each item: current stage, owner (human or agent), last activity, and any blockers (e.g. "waiting on product answer", "awaiting feasibility sign-off from a developer").
- During development, story-level progress for each work item: which stories are in build, awaiting review, deployed, or waiting on a dependency.
- Drill into an item to see its conversation history, requirement versions, feasibility report, stories, sign-offs and linked PRs.
- Stage transitions are explicit and recorded, so there is an audit trail of who (or which agent) moved what, and why.

## Design principles

- **Humans decide, agents do the legwork.** Each stage change happens only after a human signs off. Agents never approve their own work.
- **Small, safe deploys.** Large work ships as a series of small user stories, each reviewed and deployed on its own.
- **Conversation is the interface.** Users talk to agents; the structured record (requirements, status) is derived from and kept in sync with that conversation.
- **Grounded in the code.** Feasibility and estimates come from agents that actually read the project's repos, not from guesswork.
- **Specialised agents per stage.** A requirements agent, a feasibility agent, and implementation agents each have focused prompts and tools, building on the multi-agent patterns already in `patterns/`.
- **Multi-repo from day one.** Projects are collections of repos; nothing should assume a single repo.

## How this builds on FAST

FAST already gives us the foundations: authenticated frontend, AgentCore Runtime for agents, Gateway for tools, Memory for conversation persistence, and multi-agent patterns. The harness adds:

- A data model for projects, repos, work items, user stories, requirement versions, sign-offs and stage history.
- Stage-specific agents (requirements, feasibility, story breakdown, implementation).
- A sign-off mechanism that enforces the gates in the backend, not just in the UI, including who is allowed to approve each gate.
- Configurable project workflows (build, test, deploy and health checks for each project).
- Repo access tooling for agents (see [Technical decisions](#technical-decisions)).
- An execution environment where implementation agents can build and run the project's applications.
- A work-tracking UI alongside the chat experience.

## Technical decisions

### Storage

Projects, repos, work items, user stories, requirement versions, sign-offs and stage history are stored **natively in DynamoDB**, in line with the rest of the FAST stack. The harness is the source of truth, which means sign-off gates are enforced by our backend rather than depending on an external tool's permissions.

### Repo access

Agents reach a project's repos through a **Git hosting app (GitHub/GitLab) installed per project, exposed as MCP tools behind AgentCore Gateway**. These tools cover searching and reading code, creating branches, pushing commits and opening PRs. This gives us scoped, auditable credentials and lets Gateway's Cedar policies control which agents can do what (e.g. planning agents are read-only, and only implementation agents can write, after breakdown sign-off).

### Execution environment

The projects we are targeting are primarily **.NET applications that we own and trust**. Reading code is not enough during implementation: the agent must be able to **check out the repo, build it, run the application and run its tests**. The harness therefore needs an execution environment with the .NET SDK (and whatever each project needs to run, such as dependent services), defined as part of the [project workflow](#project-workflow). Because the code is first-party and trusted, the environment can be tuned for a realistic build-and-run setup, but it should still be isolated for each story so parallel stories don't interfere with each other.

### Integrations

**None at first.** The harness stands alone apart from Git hosting and the CI/CD steps defined in each project workflow. Connecting to tools like Jira or Slack can come later if adoption requires it.

## Deferred decisions

These are known problems we are deliberately not solving yet:

- **Parallel limits and branch conflicts:** how many stories can run in parallel per work item or project, and how conflicts between parallel branches are handled. To be addressed when we take on the first larger implementation ticket that needs it.
