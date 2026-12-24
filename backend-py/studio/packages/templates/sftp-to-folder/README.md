# Fetch files from an SFTP server

1. On the server, the folder of the connection needs the subfolders `out` (new files) and `done`.
2. Install the package with an SFTP connection and a folder connection.
3. Publish it and add a schedule.

A file is moved on the server only after it was written into the folder. If a run stops in between, the next one stops at the file that is already there and says so, instead of overwriting it.
