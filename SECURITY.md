# Security and data handling

- Do not commit provider API keys, database passwords, `engine/config.local.json`, `engine/data/`, imported procurement files, or exported bid documents.
- DSH-host model credentials are managed by the DSH host. The browser receives only provider/model identifiers approved by the host.
- The bundled Python engine binds to `127.0.0.1` and is called through the DSH host with an internal token. Do not expose its port to a LAN or the public internet.
- The plugin has no designed telemetry or upload channel to a third-party service. Project content is sent only to the model route selected by the user for a task, under that provider's data terms.
- Report security issues privately to the repository owner rather than adding real customer material to a public issue.

