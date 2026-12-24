# ADR-0014: Language models, agents and assistants

- **Status:** Accepted
- **Date:** 2026-12-24
- **Builds on:** [ADR-0006](0006-orchestration-engine.md) (durable replay), [ADR-0011](0011-connector-framework.md) (connectors)

## Context

Phase 6 asks for governed AI: independent of one provider, with costs, limits and a fallback, with agents that have defined tools and permissions, and with people deciding about privileged actions. AI must never get around permissions or approvals, and must not invent results.

A language model can be wrong, and text from outside can try to instruct it. So the protection must not depend on the model behaving well.

## Decision

### 1. Models are reached through a connector

The `ai` connector follows the connector contract. A connection is one model configuration: provider, model, fallback model, prices, longest answer and monthly budget. Everything the framework has therefore applies: credentials with allowed hosts, rate limits, health checks, evidence, environments.

| Provider | Used through |
|---|---|
| `anthropic` (Claude) | Anthropic's own library |
| `openai-compatible` | HTTP. Many model servers offer this interface, also on the company's own machines, so that no data leaves the company |

- **Selection and routing:** an activity names a connection. A connection for the run's environment comes first, so production can use another model than development.
- **Fallback:** the model configured as fallback answers when the first one is unavailable, declines, or gives no usable answer twice. Only models an administrator has named are used. Anthropic's own fallback feature is not used for that reason.
- **Busy provider:** up to three attempts within the operation's time limit, with the pause the provider asks for.
- **Use and cost:** every answer is recorded with its model, tokens and cost at the prices of that time, also when the operation fails. Without prices, the cost is shown as unknown.
- **Budget:** when the recorded cost of the month reaches it, new requests fail with `BudgetExceeded`, which workflows can catch. Requests already running can exceed it slightly.

### 2. Answers are checked

- The task is fixed text in the workflow. Text from outside goes to the model as data, between marks nobody outside can guess.
- `extract` returns a value only if it stands literally in the text. The platform converts numbers and dates; the model only copies.
- `classify` can only answer with one of the given categories, or none.
- Every structured answer is checked against its schema, asked for again once, and otherwise refused.

### 3. An agent may only start published workflows

The activity `aiAgent` gives a model a task, data, tools and the values it has to deliver.

- **Tools are published workflow versions** chosen by the author. The model has no other abilities: no web, no files, no code.
- The model only proposes a call. The platform checks the tool's name, the types and the conditions of its inputs, and runs it like any sub-workflow, with every step recorded.
- **A person approves** every tool that may change another system, and sees the input the model chose. The platform finds out by itself whether a workflow changes something, also deep inside. Authors cannot switch this off.
- Failures and refusals are told to the model, which may go on without the tool. If the outcome of a change is unknown, the whole execution stops.
- Every turn is a durable wait, so an agent survives a restart. The number of turns is limited.

### 4. Assistants explain, review and draft

Three assistants are part of the product: failure analyst, workflow reviewer and workflow designer. The page **AI** shows for each what it sees, may do, delivers, how its answer is checked, what happens on failure and what is recorded.

- They have no tools and change nothing. Their answers are labelled as written by AI.
- They see only what the member asking may see. Values of variables and credentials are not sent.
- The failure analyst has to quote passages of the execution. A quote that does not exist is dropped; without any, the answer is shown as a guess.
- The designer's draft is checked like any workflow. Problems go back to it up to two times. The author opens the draft in the editor and saves it, or not.
- A worker asks the model. Questions travel with the worker's heartbeat.
- **Without a model,** the platform still explains its own errors and recommends improvements by rules.

## Consequences

- The strongest protection against instructions hidden in text is that nothing they could ask for is possible without a person.
- A model can still be wrong within these limits, for example choose a wrong category. `evaluation/run.py` measures a model with known texts before it is trusted.
- Data in a request leaves the platform for the provider. Which provider that may be is the customer's decision.
- Not built: conversations with a person, knowledge bases, images as input for models, and learning from corrections.
