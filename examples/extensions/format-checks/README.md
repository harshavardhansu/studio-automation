# Format checks

An example of a connector that does not come with the platform. It needs no server and no credential.

Build and sign it, in the folder `backend-py`:

    python -m studio.extensions keygen my-key.pem
    python -m studio.extensions build ../examples/extensions/format-checks --key my-key.pem

Keep the key secret, and out of the repository. Then install the package twice, each time with the fingerprint of
the key after `--trust`, and restart both programs:

- on the platform: `python -m studio.extensions add <file> --folder <folder> --trust <fingerprint>`, with
  `STUDIO_EXTENSIONS_DIR` set to that folder;
- on every worker that is to run it: `studio-worker add-extension <file> --trust <fingerprint>`.
