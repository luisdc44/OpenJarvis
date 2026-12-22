# Deploy on Render

The repository's `render.yaml` is a minimal Render Blueprint for the
OpenJarvis API server. It builds `deploy/docker/Dockerfile`, binds the server to
Render's default web-service port (`10000`), and uses OpenAI's `gpt-4o-mini`
through the cloud engine.

## Create the service

1. Open Render's **New Blueprint Instance** flow and select your OpenJarvis
   fork.
2. Provide `OPENAI_API_KEY` when Render asks for the Blueprint secret.
3. Apply the Blueprint and wait for `/health` to become healthy.
4. Retrieve the generated `OPENJARVIS_API_KEY` from the Render dashboard and
   send it as `Authorization: Bearer <key>` with API requests.

The Blueprint pins both the `PORT` environment variable and the server's
`--port` argument to `10000`. Render's Docker command does not expand `$PORT`,
so if you customize the service port, update both values in `render.yaml`.

The Blueprint deliberately requires one provider key. Render treats every
`sync: false` environment variable as an input during initial creation, so
listing every optional cloud provider would incorrectly require credentials
for all of them. To use another provider, install its corresponding OpenJarvis
inference extra in the image, change `--model` to a model that provider serves,
and replace the secret in your own Blueprint.

Render runs `dockerCommand` in place of the image's `jarvis` entrypoint, so the
command must start with `jarvis serve`. A command that starts with `serve`
exits with status 128. This differs from `docker run IMAGE serve ...` and
Compose, which keep the entrypoint.

## The model picker

The web UI lists the model passed to `--model` first and selects it by default.
Other models of the same provider are not listed. Provider keys stay on the
server: the browser only sends `OPENJARVIS_API_KEY`.

NVIDIA's hosted NIM catalog appears only when `NIM_API_KEY` is set. Its model
list is public, but every chat request to it needs that key.

## Replace the model before it is retired

Providers retire models on published dates; check
[OpenAI's deprecations page](https://platform.openai.com/docs/deprecations) for
the model in `--model`. After that date every chat request fails while
`/health` still answers 200, so a health check does not detect it.

1. Choose the successor and confirm your OpenAI project can use it.
2. Run a second service, or a local container, with the same image and
   `--model <successor>`. The picker offers the configured model even when it is
   missing from OpenJarvis's built-in catalog.
3. Compare answers in every language you use, tool calls, streaming in the web
   UI, latency, and cost on a fixed set of prompts.
4. Change `--model` in `render.yaml` and deploy. Keep the previous value at hand:
   until the retirement date, restoring it is the rollback.

Three things need attention for a new model:

- Cost figures use the static `PRICING` table in
  `src/openjarvis/engine/cloud.py`. A model missing from it is reported as
  costing zero.
- The default agent uses the cloud engine, which sends `max_completion_tokens`
  and retries without `temperature` when a model rejects it. The direct
  streaming path in `src/openjarvis/server/cloud_router.py`, used when the
  server agent has no tools, still sends `max_tokens` and `temperature`, which
  newer models may reject.
- Managed agents and scheduled tasks can store their own model. Update those
  as well.

## Storage and free-instance limits

!!! warning "Free instances do not preserve OpenJarvis data"
    Render's free web-service filesystem is ephemeral. Everything written to
    `/home/openjarvis/.openjarvis` — including configuration, credentials,
    connector tokens, local databases, and learned state — is lost whenever
    the service restarts, spins down, or redeploys. Free instances also spin
    down after periods without inbound traffic and are not suitable for
    production or durable personal-assistant state.

For durable state, upgrade the service to a paid instance and attach a
persistent disk at `/home/openjarvis/.openjarvis`, or configure the relevant
feature to use an external managed datastore. Only data below a persistent
disk's mount path survives a restart; attaching a disk elsewhere does not
preserve the default OpenJarvis home.

The Blueprint intentionally does not declare a disk because Render does not
support persistent disks on free services.

### Add a persistent disk

This is a paid change. In your own Blueprint, replace `plan: free` and add the
disk:

```yaml
    plan: starter
    disk:
      name: openjarvis-data
      mountPath: /home/openjarvis/.openjarvis
      sizeGB: 1
```

`OPENJARVIS_HOME` must be the mount path or a directory below it, such as
`/home/openjarvis/.openjarvis/data`. It holds the memory database
(`memory.db`) and the agents, traces, telemetry, and credential files.
Conversation history in the web UI is separate: it lives in each browser's
local storage.

By default the server also keeps the text of each chat turn in `traces.db`. Set
the environment variable `OPENJARVIS_STORE_CONVERSATIONS=false`, or `enabled =
false` under `[traces]` in `config.toml`, to stop that. Personal memories keep
working. Features that learn from past chats have no new data, traces already
written stay until you delete them, and messaging channels still keep the recent
history of each chat in `sessions.db`.

## Give the assistant its identity

The [persona profile](../user-guide/persona.md) is off until you set it. In the
service's **Environment** page, add the variables you want. Names and other
private details belong there, not in `render.yaml`:

```text
OPENJARVIS_PERSONA=jarvis
OPENJARVIS_OWNER_NAME=<your name>
OPENJARVIS_OWNER_ADDRESS=<form>, <another form>
OPENJARVIS_LANGUAGE=es-MX
OPENJARVIS_SECOND_LANGUAGE=en
OPENJARVIS_TIMEZONE=America/Mexico_City
OPENJARVIS_PRONUNCIATIONS=<WRITTEN>=<Spoken>
```

Deploy a version that includes the feature, then look for `Persona: jarvis v1`
in the startup log. Removing `OPENJARVIS_PERSONA` turns it off. The profile
writes nothing to the disk and does not touch `memory.db`.

It also makes sensitive tools wait for your authorization, and refuses them in
scheduled tasks and managed agents. Check that none of yours depends on one.

## Keys for external integrations

Whoever holds `OPENJARVIS_API_KEY` is the owner and can use the owner's personal
memories. Give an external service that calls the API its own key instead: set
`OPENJARVIS_INTEGRATION_API_KEY` to a different secret. That key can only call
`/v1/chat/completions` and `/v1/models`. Its requests get no stored context, and
its attempts to use personal memory fail. Messaging channels configured in
OpenJarvis have no access to personal memory either.

Before relying on it:

- **Check write access.** The image runs as UID 10001, not root. Confirm that
  the service can write to the mounted disk: store a memory, restart the
  service, and search for it. A failure to open the memory database is not
  fatal, so the server starts and `/health` answers 200 without memory. The
  startup log shows `Memory: active` and the database path when it opened, or
  `Memory backend failed to open` and the reason.
- **Expect a short outage on each deploy.** A service with a disk runs a single
  instance and Render stops it before starting the new one.
- **Back up the databases yourself.** Render advises against recovering a
  database from a disk snapshot, because it may be restored in a corrupt state.
  The databases use write-ahead logging, so copying only the `.db` file can lose
  recent data. Use SQLite's online backup from the service shell, then copy the
  result off the disk:

  ```bash
  python -c "import os, sqlite3; h = os.environ['OPENJARVIS_HOME']; sqlite3.connect(h + '/memory.db').backup(sqlite3.connect(h + '/memory.backup.db'))"
  ```
