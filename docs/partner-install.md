# Running the assistant on a partner's premises

This note is for a partner who wants to run the assistant with no data leaving its own network: the tables, the web app and the model all on its own machines. It describes what is needed. **No local model has been tested with this assistant yet, and the quality of its answers with a local model is unknown until the evaluation in [evals/](../evals/) is run with that model.** Until then, use a local model for trials only.

## What runs where

| Part | Where | Notes |
|---|---|---|
| Survey aggregates (`data/`) | The partner's server, on an encrypted, access-controlled disk | Built by `build_agent_data.py` from the dashboard's aggregates; never in Git |
| Agreement record (`agreement.local.json`) | Same server, next to the code | Must allow `"local"` in `allowed_model_providers`; list in `model_hosts` the model server if it is another machine |
| Web app and tools | Same server | `python web/app.py`, behind HTTPS if other machines reach it |
| Model server | The same server, or a GPU machine on the partner's network | Any server of the OpenAI Chat Completions API with tool calling: Ollama, a llama.cpp server or vLLM |
| State folder (accounts, chats, feedback) | Same server | `WFP_AGENT_STATE`, out of synced folders |

Nothing needs the internet once the software and the model weights are installed: the web app loads no asset from outside, and the tools read only local tables.

## Hardware

The assistant itself (web app, tools, tables) needs little: 2 CPU cores, 4 GB of memory and 2 GB of disk are enough. The model is what needs a machine:

- **Size class.** The assistant gives the model about 10,000 tokens of instructions and tool definitions, then tool results of up to 400 rows, over up to 12 rounds. A model must handle tool calling reliably and a context of at least 32,000 tokens (64,000 is safer). In practice this points to an open-weight instruction model of roughly 30 billion parameters or more; smaller models tend to call tools less reliably. This is a starting point, not a tested recommendation.
- **Memory.** The weights take about (parameters x bits per weight / 8) bytes: about 15 to 20 GB for a 30-billion-parameter model quantized to 4 bits, about 40 GB for a 70-billion-parameter one, plus a few GB for the context. A GPU with that much memory (or two) answers in seconds to tens of seconds per model call; on CPU only, expect minutes per call, often more than the 180 seconds allowed for a question (`limits.json`).
- **Disk.** The weights, plus 10 GB for the software and the tables.

## Software

- Python 3.11 and the packages of `requirements.txt` (or `conda env create -f environment.yml`). The OpenAI-compatible path uses `httpx`, already installed with them; no other package is needed. The `anthropic` package stays installed because the tools are defined with it, even when Claude is not used.
- A model server with an OpenAI-compatible `/v1/chat/completions` endpoint that supports `tools` (function calling), and the weights of the chosen model. Check the server's documentation for tool calling with that model: some need a chat template or a flag to enable it.
- The merging repository's dashboard data (`prepare_app_data.R`), to build the tables (README, "Use it on the real data").

## Network

- The web app listens on `127.0.0.1:8011` by default. To serve others, put HTTPS in front of it and set `HOST` and `WFP_AGENT_SECURE_COOKIE=true` (README).
- The model server should accept connections from the assistant's server only (a firewall rule, or the same machine).
- No outbound connection is needed. If the model server is on another machine, its traffic stays on the partner's network: use TLS if that network is shared.

## Configuring the provider

```powershell
$env:WFP_AGENT_PROVIDER = "openai_compatible"
$env:WFP_AGENT_BASE_URL = "http://127.0.0.1:8080/v1"     # or http://gpu-server.partner.local:8000/v1
$env:WFP_AGENT_MODEL = "the-model-id-the-server-knows"
$env:WFP_AGENT_TIMEOUT = "170"                           # seconds for one model request
# $env:WFP_AGENT_API_KEY_ENV = "LOCAL_MODEL_KEY"         # only if the server asks for a key; the key itself goes in LOCAL_MODEL_KEY
```

And in `agreement.local.json`:

```json
"allowed_model_providers": ["local"],
"model_hosts": ["gpu-server.partner.local"]
```

`model_hosts` is needed only when the model server is not this computer. With real tables, the build, the tools and the web app refuse to run when the configured provider is not allowed.

Then check, in order: `python wfp_cli.py list_rounds` (the tables), `python ask.py "Which validation checks fail?"` (the model calls the tools), and the web app.

## Before relying on it

1. Run the evaluation in `evals/` with the local model, first on the demo tables, then on the real tables on the partner's computer, and compare its results with thresholds set before the run.
2. Keep the report with the model id and the server's version: a change of either needs a new evaluation.
3. Until a report meets the thresholds, say to every user that the answers come from an untested local model.
