# Xcution

A local web UI that gives an Ollama model hands: it can work with your files, search the web,
read pages, download files, call APIs and (optionally) run shell commands. **You approve every change.**

## Quick start (Linux)

1. Install and start [Ollama](https://ollama.com), and pull a model that supports tool calling
   (Llama 3.1+, Qwen 2.5 / Qwen 3, Mistral based models):
   ```bash
   ollama pull qwen2.5:7b      # or your own model
   ```
2. Run Xcution:
   ```bash
   ./run.sh
   ```
   The first run creates `.venv/` and installs the requirements.
3. Open **http://127.0.0.1:8765**. Add a folder on the left, pick your model at the top and start chatting.

## How it keeps you in control

| | |
|---|---|
| **Allowed folders** | The model can only see and change files inside the folders you add. Paths like `../` or symlinks leading out are blocked. |
| **Tool switches** | Turn any tool group on or off at any time. Turned-off tools aren't even shown to the model. |
| **Permission cards** | Every write, move, delete, download, API call and shell command waits for you: **Allow**, **Allow for this chat**, **Deny**, or **Deny + tell it why**. You see a diff for file edits. |
| **Shell is off by default** | When on, each command is shown word for word and needs approval every time (no "allow for chat"). It starts inside an allowed folder, but a command can reach outside it, so read them. |
| **Pause** | Stops the agent immediately, denying anything pending. |
| **Activity log** | Everything is logged to `data/actions.jsonl`. |

Reading files, listing folders, web search and reading pages don't need approval, since they change nothing.

## Tools

| Group | Tools |
|---|---|
| Read files | `list_dir`, `read_file`, `search_files` |
| Write files | `write_file`, `make_folder`, `move_path` |
| Delete files | `delete_path` |
| Web search | `web_search` (DuckDuckGo, free, no key) |
| Read web pages | `read_page` |
| Downloads | `download_file` (500 MB limit, saved into an allowed folder) |
| API calls | `api_call` (any method, headers, body) |
| Shell | `run_shell` (off by default) |

## Settings

Environment variables:

- `OLLAMA_HOST`: where Ollama runs (default `http://localhost:11434`)
- `XCUTION_PORT`: port for the UI (default `8765`)
- `XCUTION_DATA`: where settings and the log are kept (default `./data`)

The UI only listens on `127.0.0.1`, so other devices on your network can't reach it.

## A note on safety

Models that had their refusals removed will follow any instruction, including ones hidden inside
web pages or API responses (prompt injection). The permission cards are your safety net: read
them before you click Allow, especially for shell commands and API calls that send data out.
