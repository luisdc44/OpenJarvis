# Persona profile

A persona profile gives the assistant a permanent identity: its personality, how
it addresses you, your languages and time zone, and rules about honesty and
autonomy. It applies to every new conversation, with any model.

The profile has two parts:

- **The personality** is a versioned template in the repository,
  `src/openjarvis/prompt/personas/jarvis.v2.md`. It holds nothing personal.
- **Your details** come only from environment variables. Do not commit them.

## Turn it on

| Variable | Example | Purpose |
|---|---|---|
| `OPENJARVIS_PERSONA` | `jarvis` | Turns the profile on, with the newest version. `jarvis@1` pins one. Without it, nothing changes. |
| `OPENJARVIS_OWNER_NAME` | `Ada Example` | Your name. |
| `OPENJARVIS_OWNER_ADDRESS` | `señora, Ada` | Forms of address, separated by commas. |
| `OPENJARVIS_LANGUAGE` | `es-MX` | Main language. |
| `OPENJARVIS_SECOND_LANGUAGE` | `en` | Secondary language. |
| `OPENJARVIS_TIMEZONE` | `America/Mexico_City` | Used when the client sends no time zone. The web UI sends the browser's. |
| `OPENJARVIS_PRONUNCIATIONS` | `ACMEX=Ac Mex` | Written and spoken forms, separated by `;`. Also applied to speech synthesis. |
| `OPENJARVIS_PERSONA_NOTES` | `Prefer tables for figures.` | Extra preferences, up to 2,000 characters. The rest is cut. |
| `OPENJARVIS_PERSONA_FILE` | `/path/to/personality.md` | Replaces the personality with your own Markdown file. |

Restart the server after a change. The startup log shows `Persona: jarvis v2`,
without your details, and how many characters of notes it uses or cuts. To go
back, set `jarvis@1`, or remove `OPENJARVIS_PERSONA` for no profile at all.

The server's security filter also applies to the prompt. Email addresses and
other personal data in the notes reach the model as `[REDACTED:…]`.

Your name, forms of address, pronunciations and notes are sent to the model
provider in requests authenticated with your own key. Requests with
`OPENJARVIS_INTEGRATION_API_KEY` and messages from channels get the personality
without those details.

## Change the personality

- **A preference:** use `OPENJARVIS_PERSONA_NOTES`. Describe concrete choices
  ("one dry remark per reply", "give the number first") or paste a short sample
  dialogue. Labels such as "elegant" change little.
- **More or less variety:** set `OPENJARVIS_TEMPERATURE` between 0 and 2; the
  default is 0.7. It applies to every agent without its own value. The
  temperature in the web Settings does not reach the chat agent. A model that
  rejects the parameter is called without it.
- **Another personality:** write a Markdown file outside the repository and set
  `OPENJARVIS_PERSONA_FILE`.
- **A new shared version:** add `jarvis.v3.md` next to the others.
  `OPENJARVIS_PERSONA=jarvis` uses the highest version.

In the file, `{address}` becomes a comma and your first form of address, or
nothing for other callers.

Start a new conversation to judge a change. Earlier replies are sent again with
each message, and the model imitates them.

None of these removes the rules on honesty, authorization and memory. They come
before the personality, and the prompt says that they win any conflict. A custom `default_system_prompt`, `SOUL.md`,
`MEMORY.md` and `USER.md` still apply. The stock `default_system_prompt` is left
out, because it says that the assistant is called OpenJarvis.

Agents that build their prompt with `SystemPromptBuilder` use the profile:
`simple`, `orchestrator`, `operative`, `monitor_operative` and managed agents.
Others, such as `native_react` and the web UI's Deep Research mode, do not.

## Authorization of sensitive actions

While a profile is on, the server does not run these tools on the model's word:

- `channel_send`, and `http_request` with any method but `GET` or `HEAD`
- `browser_click` and `browser_type`
- `file_write`, `apply_patch`, `git_commit` and database writes
- `shell_exec`, code interpreters and `repl`
- changes to skills or to the user profile, and running queued actions
- every MCP or plugin tool, because its description cannot be verified

In the web chat, the reply ends with the exact action and a code:

> 🔒 **Authorization needed.** Nothing has been executed. Action: `channel_send` …
> To run it exactly as shown, reply only: **Authorize 482913**

Your whole message must be that sentence (`Autorizo 482913` works too). The code
works once, for ten minutes, and only for you. The server runs the arguments it
showed, even if the model sends others, and reports the outcome. A restart
cancels waiting actions.

In a terminal, `jarvis` asks you directly. Scheduled tasks, managed agents,
channels and integrations have nobody to ask, so these tools are refused there.
Tools that already required a confirmation, such as `shell_exec`, stay
unavailable in the web chat.

### External services

Give services such as n8n or an ElevenLabs agent
`OPENJARVIS_INTEGRATION_API_KEY`, never your own key. Whoever holds your key is
you: an automation with it could read a code in one reply and send it back.

With the integration key, a service can chat with the assistant in character. It
gets none of your details or memories, and sensitive tools are refused. If a
request brings its own `tools`, it goes straight to the model with the system
prompt of the caller, so put the character there too.

When the assistant should start a workflow, make the webhook accept only `POST`.
A `GET` is treated as reading and needs no authorization.

What this does not cover:

- It governs tools run by OpenJarvis. An agent that runs its own external
  program, such as `claude_code`, has its own controls.
- A `GET` request or a web search can carry information in its address.
- The rest of the behaviour, such as tone or not claiming something it did not
  do, is an instruction to the model. Smaller models follow it less reliably.
