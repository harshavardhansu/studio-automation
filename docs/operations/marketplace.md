# Templates and packages

For administrators. Design: [ADR-0019](../adr/0019-packages-and-extensions.md).

## Install a template

1. **Marketplace**, choose one, **Details**. Read what it can do and what it needs.
2. **Install:** choose the project, and say how your connections and settings are called.
3. Open the automation. What is missing is listed there, for example who approves.
4. Publish it and run it once by hand. Then add a schedule or a rule, if you want.

| Template | Needs |
|---|---|
| Alert by mail | a mail connection. For **Monitoring > Rules** |
| Report from a database by mail | a database, a folder on a worker, a mail connection |
| Documents from a folder | a folder on a worker, a document type |
| Fetch files from an SFTP server | an SFTP connection, a folder on a worker |
| Approval above an amount | a role that approves |

## Use a package from somebody else

1. Ask the publisher for the fingerprint of the key **in another way than the package**, for example on the phone.
2. **Upload a package.** The platform shows the key of the file. Compare, and trust it only if both are the same.

Only trust publishers you would also let change your workflows. **Publishers and keys > Stop trusting** blocks further installations; what is installed keeps running.

## Update

**Installed > Update.** The new workflows go into the drafts. Published versions keep running until you publish. If somebody changed a workflow, you decide whether to keep or replace it.

## Pass on your own work

**Create a package** makes a signed file from an automation and the workflows it runs. It contains no connections, credentials, values or roles. Before you give it away, look at texts and addresses inside the workflows: the platform only recognizes typical passwords and keys.

## Connectors from others

See [Writing a connector as an extension](../engineering/extensions.md#install). The operator of the platform and the owners of the workers install them, not a tenant.
