# Documents from a folder

1. Create the document type on the page *Documents*, if you do not have it.
2. Install the package with a folder connection. The folder needs the subfolder `in`; `done` and `rejected` are created.
3. Open the workflow. In *Read the document*, choose the document type and who reviews.
4. In *Remember the result*, or after it, add what should happen with the values, for example a database statement.
5. Publish it and add a schedule.

A file is only moved after its document was accepted or rejected. If something fails in between, the next run reads the file again.
