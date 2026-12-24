# ADR-0015: Documents

- **Status:** Accepted
- **Date:** 2026-12-24
- **Builds on:** [ADR-0007](0007-workers-and-browser-runtime.md) (workers), [ADR-0014](0014-ai-models-agents-assistants.md) (language models)

## Context

Phase 6 asks for reading documents with classification, fields, tables, confidence, rules, human review, history and evidence. The result must be reliable enough to act on, and it must be clear when it is not.

## Decision

### 1. Rules first, a model for gaps, a person for doubt

1. A worker reads the words of the document: from the PDF itself, or by text recognition from a scan. Crooked and turned scans are straightened.
2. **Document types** say what to look for: captions, patterns, table headings, rules. The same file always gives the same result.
3. If a required value is missing or uncertain, and the document type names a language model, the model is asked for it. If it does not answer, the work goes on without it.
4. The platform checks the result. If something is missing, uncertain, breaks a rule or differs from expected values, a person decides.

### 2. Confidence says how a value was found

It is computed by rules, not estimated, and every deduction has a reason that people can read. It is not a probability.

| Origin | Confidence |
|---|---|
| Beside its caption, text of the PDF | 1.00 |
| the same, from a scan | 0.90 |
| By its pattern only | 0.80 |
| By a language model | 0.75 |
| The document has contradicting candidates | × 0.60 |
| Rule and model found the same value | at least 0.90 |

Values below the limit of the document type (0.80 unless changed) go to a person. How well a type is really read is measured from the corrections people make. Documents accepted without a person are counted apart, because nothing is known about them.

### 3. Review is a decision like an approval

The activity `processDocument` waits for a member of the reviewer role. The reviewer sees the page beside the values, corrects them and accepts, or rejects with a reason. Accepting values that still break a rule needs a reason, too.

### 4. History is never overwritten

The original with its SHA-256, what the machine read, and every decision with its corrections are stored. The application has no right to change a stored reading.

### 5. Files from outside are untrusted

- The type is decided by the content of the file, not by its name: PDF, PNG, JPEG or TIFF, at most 20 MB and 30 pages.
- They are opened in a separate process with limited memory and time. A file that makes it crash or hang fails with an explanation.
- The original is only offered as a download, never shown inside the application.
- Text that seems to give instructions to an AI is reported to the reviewer.

## Alternatives

- **A cloud service for documents:** would send every document to another company and make results depend on it.
- **A language model for everything:** simpler to set up, but the same file could give different results, and there would be no reason for a value.
- **Another text recognition (Tesseract, RapidOCR):** would also run on Linux. The one in Windows needs no installation and was accurate in the tests, but reports no certainty of its own.

## Consequences

- Text recognition needs a Windows worker with a suitable language. Tested in English only.
- Values are found beside or below captions. Free text, handwriting, check boxes and tables without headings need a person or a model.
- Originals are stored in the database. For very many documents, a separate file store would be better.
- Files are not checked for viruses.
