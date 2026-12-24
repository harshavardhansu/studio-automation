# Example bots of Automation Anywhere

Unchanged copies from [AutomationAnywhere/aa-code-community-edition](https://github.com/AutomationAnywhere/aa-code-community-edition), commit `cd8662195df9d2cfc8299365aade0a95afd9207a`, folder `tests/fixtures`. Copyright of its contributors, Apache License 2.0 (`LICENSE`, `NOTICE`). They are used to test the migration with bots this project did not write.

| File | What the bot does |
|---|---|
| `RPAChallenge_Recorder.json` | Fills the form of rpachallenge.com ten times with the rows of an Excel file |
| `ExcelDownloadLoop_macOS.json` | Downloads an Excel file and adds up a column. According to its authors, it ran on a real device: 390 rows |
| `DateResolver.json` | Reads a date in one of several formats, with nested error handling |
| `FetchEmails.json` | Reads mails through a web service and collects them |
