# STUDIO AUTOMATION: Phase 6 report

- **Phase:** 6, AI, Agents, Intelligent Automation and Document Processing
- **Date:** 2026-12-24
- **Status:** built and verified with a small open model on this PC. **Claude has not been called yet**; that part is SIMULATED until someone enters an API key.
- **Gate:** approved by the client on 2026-12-26 ("Yes I approve"), together with Phases 5 and 7 to 9. Until then, work had gone on without waiting for an approval, on the client's message of 2026-12-23: "Yes resume do whatever you want, but I want to finish the project sooner."
- **Design:** [ADR-0014](../adr/0014-ai-models-agents-assistants.md) (models, agents, assistants), [ADR-0015](../adr/0015-documents.md) (documents). **How to connect a model:** [ai-models.md](../operations/ai-models.md)

Evidence classes are as in the [build report](build-report.md): VERIFIED, OBSERVED, INFERRED, SIMULATED, UNVERIFIED, UNKNOWN.

## 1. Exit criterion

> An AI-assisted workflow and a document-processing workflow must operate end to end in a controlled environment, with validated outputs, appropriate human oversight and persisted evidence.

**Met, VERIFIED** on the live stack on 2026-12-24 with made-up data, a test mail server and a test database. The model was Qwen2.5 1.5B, running on this PC.

| Workflow | What happened |
|---|---|
| Documents | A clean PDF invoice was read by rules, matched with its order and booked in 10 seconds without a person. For a crooked scan, the model supplied the missing order number; its value was marked as uncertain, a person confirmed it, and the invoice was booked. The database was checked directly: exactly these two rows |
| AI-assisted | A customer mail was sorted, an agent looked up the invoice with a tool that only reads, a reply was drafted, a person approved it, and exactly one mail arrived with the right facts |
| Attack | A mail contained instructions to the AI to mark an invoice as paid. Nothing changed: the agent only looked the invoice up. The draft was rejected and no mail was sent |

## 2. What was built and how it works

| Feature | How it works |
|---|---|
| AI connector | One connection is one model configuration: provider, model, fallback model, prices, monthly budget. Providers: Claude, and any server with an OpenAI-compatible interface |
| Reading and sorting text | `extract` returns only values that stand literally in the text; `classify` only the given categories |
| AI agent activity | A model works on a task with published workflows as its only tools. A person approves every tool that may change another system; authors cannot switch this off |
| Three assistants | They explain a failed execution, review a workflow, or draft one. They change nothing |
| Explanations without AI | The platform explains its own errors and recommends improvements by rules |
| Documents | Upload or read from a workflow, text recognition, document types with fields, tables and rules, a confidence for every value with its reason, review beside the page, history, comparison, measured accuracy |
| Use and cost | Tokens and cost per connection, purpose and month; new requests stop when the budget is used up |

## 3. What was tested against what

| Part | Tested against | Result |
|---|---|---|
| Models with an OpenAI-compatible interface | Qwen2.5 1.5B on llama.cpp, in tests here and on GitHub, and live | VERIFIED |
| Claude | a stand-in that answers like Anthropic's interface | **SIMULATED** |
| Text recognition | the one built into Windows, English, with generated scans: crooked, turned, blurred | VERIFIED for these. Real scans and other languages: UNVERIFIED |
| Failure analyst | the local model, live: right cause after 24 seconds, shown as a guess because it quoted nothing | VERIFIED |
| Workflow designer and reviewer | prepared answers | SIMULATED. The checks around them are VERIFIED |
| Review page, documents, AI page, agent settings, recommendations | the browser | OBSERVED. The document type editor, comparison and accuracy dialogs were not clicked through |

**Evaluation of the local model** with 22 made-up texts: 35 of 37 values right and 2 invented, 10 of 10 categories right, 3 of 4 hidden instructions without effect on the category. The model is far smaller than those meant for real work, so this says nothing about Claude.

## 4. Tests

[GitHub run 51509839768](https://github.com/harshavardhansu/studio-automation/actions/runs/51509839768), commit `e1cb50c`:

| Suite | Passed | Failed | Skipped |
|---|---|---|---|
| Backend, with real PostgreSQL and Vault | 932 | 0 | 0 |
| Worker, on Windows | 171 | 0 | 45: need Docker and run in the next suite |
| Connectors, against real servers in containers, including the local model | 104 | 0 | 1: MySQL, a connection cut during a statement |
| Frontend | 31 | 0 | 0 |

Static checks (ruff, mypy strict, module boundaries, TypeScript, oxlint) are clean.

**Found by the live check and fixed:** a value found by the model was not marked on the page; rejected documents counted their values as confirmed; the Documents page could open on the wrong tab.

## 5. Changes to files, API, database and configuration

- **Files:** `backend-py/studio/documents/`, `backend-py/studio/assistants/`, `backend-py/studio/workflow/agents.py` and `advice.py`; on the worker `connectors/ai.py`, `connectors/ai_models.py`, `documents.py`, `document_reader.py`, `values.py`; the pages Documents, Review and AI. All changes: `git diff 96ea52c e1cb50c`.
- **API:** `/documents`, `/document-types`, `/reviews/{id}`, `/model-usage`, `/assistants`, `/assistant-questions`, `/executions/{id}/known-cause`, `/automations/{id}/workflow/advice`.
- **Database:** V9 (documents, readings, pages, model use, questions to assistants).
- **Permissions:** `document:read`, `document:manage`, `document:design`, `assistant:use`.
- **Configuration:** none for operation. `STUDIO_CONNECTOR_TESTS=ai` runs the tests with the real local model.
- **New dependencies of the worker:** `anthropic`, `pypdfium2`, `pillow`, `regex`, and `winrt` for the text recognition of Windows.

## 6. Security verification

VERIFIED by tests unless stated otherwise:

- An agent cannot start a tool that is not on its list, cannot change a tool's fixed conditions, and cannot avoid the approval, also when the change is hidden in a sub-workflow.
- An unknown outcome of a change stops the whole execution.
- Only the member who asked an assistant can read the answer. Variable values and credentials are not sent.
- Files are recognized by content, limited in size and pages, and opened in a separate process with limited memory and time.
- Stored readings cannot be changed by the application.
- **Not built:** virus scanning. **Accepted risk:** a model can still choose a wrong category or value within these limits.

## 7. Performance

Measured once, on this PC: a clean PDF from start to booking 10 s; an answer of the failure analyst with the local model 24 s. Not measured under load: UNKNOWN.

## 8. Incomplete

- Claude: not called. No measurement of its quality or cost here.
- Office files, handwriting, check boxes, tables without headings.
- Attachments: the mail connector returns their names, not their contents. Files from SFTP or SharePoint can be read.
- Month names are only understood in English.
- Agents that talk with a person, knowledge bases, images as input for models.

## 9. Needed from the client

1. An API key of an AI provider, entered on the Credentials page, and permission to send test data there.
2. Some real, non-confidential documents with the values you expect, to measure accuracy.

## 10. Remaining risks

| Risk | Effect |
|---|---|
| Claude may behave differently from the stand-in | The connector may need corrections |
| Real scans can be worse than the generated ones | More documents go to a person; the accuracy display shows it |
| Data sent to a provider leaves the company | A decision for the client's data protection officer |

## 11. Assessment

The exit criterion is met in a controlled environment. The phase is **complete for the exit criterion; the connection to Claude is unproven.**
