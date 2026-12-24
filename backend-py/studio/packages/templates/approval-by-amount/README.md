# Approval above an amount

1. Add the configuration entry `approval.limit`, a number.
2. Open the workflow and choose in *Ask for approval* whose role decides.
3. Publish it, and call it from your workflows with *Run sub-workflow*.

`approved` says whether the work may go on; `decidedBy` is `limit` when nobody had to be asked.
