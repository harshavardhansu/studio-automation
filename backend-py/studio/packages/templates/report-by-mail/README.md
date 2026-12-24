# Report from a database by mail

1. Install it with a database connection, a folder for the files, and a mail connection.
2. Open the workflow and replace the SQL statement in *Read the rows*. Give the columns names that people understand; they become the headings.
3. Add the configuration entry `report.recipients`: addresses, separated by commas.
4. Publish it and add a schedule.

If the query finds nothing, no mail is sent and `rows` is 0.
