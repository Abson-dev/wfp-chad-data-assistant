<img src="web/static/logo.svg" alt="" width="64" height="64">

# WFP Chad data assistant

[![Tests](https://github.com/Abson-dev/wfp-chad-data-assistant/actions/workflows/tests.yml/badge.svg)](https://github.com/Abson-dev/wfp-chad-data-assistant/actions/workflows/tests.yml)

Ask, in English or French, how the WFP Chad resilience surveys were merged, what is wrong or fixed in them, what they show, and what WFP's assistance cost per household. Every answer comes with its table, a chart when it helps, a CSV download and the tool calls behind it.

> *How was rCSIBorrow merged across the rounds, and what was wrong with it?*
>
> *Which validation checks fail, and which data issues are still open?*
>
> *Quelles régions ont le plus souffert de chocs au cours des 12 derniers mois en 2023 ?*
>
> *What did WFP's assistance cost per household in the 2023 Annual survey, and how is it built?*

It is the AI companion of the [WFP Chad data merging repository](https://github.com/Abson-dev/WFP_Chad_Cost_Benefit_Analysis_data_merging), which merges 10 household survey rounds of WFP's Integrated Resilience Programme in Chad (the 2018 baseline to the 2023 annual survey) for IFPRI's cost-benefit analysis, and adds the cost of WFP's assistance to each household (merged file v19 for version 0.9.9, with crop production and sales and the sources of the food eaten). The counts of households and columns are not repeated here, as they change with each merged file: the web app's "Rounds and data" page and `get_merge_status` give those of the tables in use. It reads the aggregates that the repository's dashboard already publishes. This repository holds code and documentation only. The survey data belong to WFP and are not here.

> **Status: tested offline, not yet with the live model.** The tools, the build, the web app and the security rules are tested, on invented data and on the real tables. The quality of the model's own answers is not: run [the evals](#test-it) before relying on it.

![The home page of the web app on the invented dashboard](docs/screenshots/home.png)

![A trend by season, with the table behind it, on the invented dashboard](docs/screenshots/trend-chart.png)

*Invented dashboard and scripted replies (or the server's fixed example), as in every screenshot here: no figure is real. `python docs/make_screenshots.py` takes them again.*

## Try it in two minutes

No survey data and no API key are needed to see the tools work on an invented dashboard. You need Python 3.11 or [conda](https://conda-forge.org/download/).

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python demo/make_demo_data.py                        # invented tables in demo_data/ (a few seconds)
export WFP_AGENT_DATA=demo_data                      # Windows PowerShell: $env:WFP_AGENT_DATA="demo_data"

python wfp_cli.py list
python wfp_cli.py trace_variable variable=rCSIBorrow
python wfp_cli.py get_merge_status module=Shocks
python wfp_cli.py suggest_mapping new_round=R11 family=Shocks    # an invented new round
python wfp_cli.py rank_regions indicator=fcs_pb round_id=R10
```

To chat with it, set an [Anthropic API key](https://console.anthropic.com) as `ANTHROPIC_API_KEY` and run:

```bash
python manage_users.py add you@example.org --name "Your Name" --admin   # your account (password typed, not shown)
python web/app.py                                    # then open http://127.0.0.1:8011 and sign in
```

Everything built from the invented dashboard is labelled synthetic, in the tools and in the web app.

## How it works

```mermaid
flowchart LR
  A["Merged file<br/>(household records)"] -->|"prepare_app_data.R<br/>(dashboard, runs locally)"| B["Dashboard aggregates<br/>cells under 30 suppressed"]
  B -->|"build_agent_data.py"| C["data/<br/>aggregates and metadata"]
  C --> D["22 read-only tools"]
  R["Reference documents<br/>(SQLite FTS5 index)"] --> D
  D <--> E["Claude"]
  D -->|"publish_result:<br/>checked by the server"| F["Chart, table, CSV,<br/>sources"]
  E --> F
  E -->|"every figure checked<br/>against the tool results"| F
```

The dashboard's `prepare_app_data.R` is the only step that reads household data. `build_agent_data.py` reshapes its aggregates, adds the issue list, the module list and the indicator catalogue, and refuses to build if any table carries a household-level column. The model chooses which tools to call and which columns and chart type to show. It never sees a household record, writes no code that runs, and cannot change any file.

| Rule | How it is enforced |
|---|---|
| **No household data reaches the model** | The build reads only the dashboard's aggregates, and stops if a table has an identifying column (ID, village, GPS, interview date). The tools read only `data/`. Tests check every table. |
| **Small cells stay hidden** | Regional cells under 30 households are suppressed by the dashboard, and the tests check it. A cost per household of fewer than 30 households or recipients is hidden with its total and its count; in a round where one is hidden, the round's intervention, capacity and total cost means are hidden too, since they would give it back. A hidden cell is never the only hidden one of a group shown with its total (regions with the figure for all surveyed households, answers with the number answering): one more cell is hidden with it, and hidden cells show no household count, so that no hidden cell can be worked out by difference (provisional rules, [`small_cells.py`](wfp_agent/small_cells.py); `complementary_hiding` in [`limits.json`](limits.json)). |
| **Numbers come from tools** | The instructions forbid estimating and arithmetic, and the tools compute the changes and gaps. After each answer, [`grounding.py`](wfp_agent/grounding.py) looks for every figure in the tool results of the question, at the precision written; one not found is shown to the reader as unverified, one found only in the question, an earlier answer or the instructions is shown apart, and the reader is told how many small numbers and years were not checked. It also checks the claim around a number, conservatively: a sentence whose direction word contradicts its two figures ("rose from 45.2% to 38.1%") is a direction mismatch, and a percentage found only among counts (or a count found only among percentages) is a unit mismatch; a figure whose source column has no known unit is counted as "unit not checked". On a mismatch the model is asked once to correct the sentence or remove the claim, and the reader sees the check of the answer kept. Each answer lists its tool calls, and its full trace can be downloaded. |
| **Cautions reach the reader** | Each tool keeps its cautions with its result: rounds of different series, no panel and no significance test, hidden small cells, flagged defects, a correlation that is not causation, text quoted from the reference documents. Under every answer the server shows the union of all of the question's cautions, in the web app and in `ask.py`, whatever the model wrote and whether or not it published a table. |
| **Every result says where it comes from** | Under each answer the web app shows its provenance: demo or real data, the merged file, the date the tables were built and a fingerprint of them (SHA-256 recorded by the build), the assistant's version and git commit, the model, and the rounds and periods the answer's tables cover. Under each published table or chart: the tool and its arguments, its rounds, the cautions of its tool result (coverage and notes), and the same versions. Names, dates, hashes and versions only, never a value of the data. `ask.py`, the trace and the eval report carry them too. |
| **No story the data cannot tell** | The instructions forbid attributing a change to causes the tables do not measure (rainfall, prices, conflict, the programme), and policy advice. They also ask for each figure's population, place, period and unit, say that the figures are unweighted sample estimates with no confidence interval, ask the model to say what is missing rather than approximate, to correct a sentence the figure check finds wrong, and to give the answer first and the caveats after. Eval questions test these rules. |
| **Known defects are visible** | Every figure comes as merged and with the dashboard's indicative corrections, with a flag and its reason where a defect is known. |
| **Charts cannot mislead on season** | The server refuses a line joining the lean-season (PDM) rounds to the post-harvest rounds, a chart with duplicate rows, and non-numeric axes. |
| **Text from the model cannot run** | The browser inserts it as text; a strict Content-Security-Policy forbids outside scripts, and nothing is loaded from outside the app. |
| **Each question is bounded** | 12 tool rounds, 180 seconds and 500 rows, and 100 questions a day on one computer, in [`limits.json`](limits.json). |
| **Access is personal** | Every page needs an account created by the administrator ([`manage_users.py`](manage_users.py)); nobody signs up. Passwords are hashed with scrypt and the temporary one must be changed at the first sign-in. Sessions can be ended by the server; 5 failures lock an account for 15 minutes; sign-ins, failures and changes are logged. Each person sees only their own chats. The app listens on this computer only by default. |

**Regional aggregates are sent to the model provider (the Anthropic API by default) when a question needs them. Agree this use with WFP before sharing the assistant.** Chat history stays in the user's browser and can quote regional values. The accounts, the chats, the opinions on the answers and the counts of questions stay in the app's state folder on the computer that runs it: `%LOCALAPPDATA%\wfp-chad-data-assistant` on Windows (out of OneDrive, which can corrupt a database it syncs), `local/` elsewhere, never in the repository. The browser keeps no chat.

## Linked with the dashboard

The assistant and the [dashboard](https://abson-dev.shinyapps.io/wfp-chad-data-merging/) share their figures: `build_agent_data.py` reads the dashboard's aggregates, so rebuild the assistant's tables after each dashboard refresh. Each published result links back to the dashboard page that holds it (for example `#page=costs`), which opens after the dashboard's login. The dashboard's About page describes the assistant, and shows an "Ask the assistant" link once it is hosted (`WFP_ASSISTANT_URL` on the dashboard's server).

## Four ways to use it

| Way | Needs | For |
|---|---|---|
| **Web app**: `run_web.bat` (Windows) or `python web/app.py` | `ANTHROPIC_API_KEY` | Chat, charts, tables, CSV |
| **Command line**: `python ask.py "..."` | `ANTHROPIC_API_KEY` | One question, or interactive |
| **Skill**: [`skill/SKILL.md`](skill/SKILL.md) with `wfp_cli.py` | An assistant that loads skills, such as Claude Code | The same tools from the assistant you already use |
| **MCP server**: `python mcp_server.py` | An MCP client, such as Claude Desktop or Claude Code | The same tools, with their cautions and provenance, in any app that speaks the Model Context Protocol ([below](#mcp-server)) |

Anyone can run the tools directly with `python wfp_cli.py`, with no API key.

In the web app, the welcome page and the side bar also give:

- **See an example**: a fixed answer the server writes from the tables, with its chart, check and trace. It needs no API key, costs nothing and does not count against the daily limit.
- **How it works** and **Rounds and data**: how an answer is made and checked, how to read the figures, the data version, the rounds and the tools.
- **An opinion under each answer** (useful or not, with a comment), kept in `feedback.jsonl` in the state folder, with the account that gave it. Read it to find weak answers; a question that failed is a good new line for `evals/questions.csv`.

Under each answer and in the question box:

| Feature | What it does |
|---|---|
| **Download the report (HTML)** | One standalone file for the answer, built in the browser from the answer on screen: the question, the answer, the chart (SVG), the table, the cautions, the figure check, the documents cited, the provenance and the tool calls, with a banner on demo data. No script, inline CSS only, and a policy that lets it load nothing: it reads offline and prints. Every text is escaped. |
| **Ask next** | Two or three follow-up questions that the server builds from the answer's tool calls and tables, with no model call ([`followups.py`](wfp_agent/followups.py)): after a national trend the same by region, after a ranking the trend in the top region, after a comparison of two rounds the same by region, after a document search a data question on its topic. Only what the tools can answer: no cause, forecast, advice or hidden value. In the language of the question. A click asks it. |
| **@ a place** | Typing `@` lists the regions of the tables (`GET /api/places`, names and codes only, behind the sign-in); accents are ignored, arrows move, Enter or Tab picks, Escape closes. The region picked shows as a removable chip and is sent with the question; the server checks it against the tables (an unknown one is dropped) and the model reads one line before the question, `[Place selected: Lac (region)]` or `[Lieu choisi : Lac (région)]`, which its instructions call the user's selection, data and not an instruction. The chat keeps the question as typed. |

![The fixed example written by the server, on the invented dashboard](docs/screenshots/example.png)

## MCP server

[`mcp_server.py`](mcp_server.py) serves the read-only tools of `wfp_cli.py` over the Model Context Protocol, so that Claude Desktop, Claude Code or another MCP client can call them. It needs no API key: the client's own model answers. Each result ends with the cautions of its table and a provenance line (demo or real data, merged file, build date, fingerprint of the tables, assistant version), since no web app is there to show them. The server also gives the client short answering rules (its instructions) and the web app's full rules as the prompt `wfp_rules`. There is no `publish_result`: the rules ask the client's model to show the rows. The web app's figure check is the tool `check_answer` (read-only): the client's model passes it its draft and the question, and it checks the draft with [`grounding.py`](wfp_agent/grounding.py) against the last 40 tool results this server returned in the session (data and documents apart). It reports the figures found, those found nowhere, those found only in the question or the instructions, unit and direction mismatches, the figures found only in the documents, and how many were not checked; the instructions ask the model to call it before answering and to fix what it reports.

Claude Desktop (`claude_desktop_config.json`, Settings, Developer, Edit config), with the paths of this computer:

```json
{
  "mcpServers": {
    "wfp-chad-data": {
      "command": "C:\\path\\to\\wfp-agent\\python.exe",
      "args": ["C:\\path\\to\\wfp-chad-data-assistant\\mcp_server.py"],
      "env": { "WFP_AGENT_DATA": "C:\\path\\to\\wfp-chad-data-assistant\\demo_data" }
    }
  }
}
```

Claude Code: `claude mcp add wfp-chad-data -- python mcp_server.py`, from the root of this repository.

**Real tables** are served only while the data-sharing agreement is valid, as for the other ways, and only when the configuration also says which model provider the client sends the results to: `"WFP_MCP_CLIENT_PROVIDER": "anthropic"` for Claude Desktop or Claude Code, `"local"` for a model on this computer or on a host of `model_hosts`. It must be in the agreement's `allowed_model_providers`. The server cannot see the client's model, so this is the declaration of the person who sets it up: do not connect the server to a client whose model the agreement does not cover. The client keeps its own history of the results it received, outside this app's state folder.

## What it can answer

| About | Tool | Gives |
|---|---|---|
| **The merge** | `trace_variable` | For a variable and each round: the source column, type, coverage, question and value labels, and the share of households whose merged value equals the raw one |
| | `suggest_mapping` | A draft mapping of a **new round**: for each harmonised variable of a family, the three likeliest columns of the new file, why (same name as an earlier source, or close question label and name), and the source used last. From the file's column names, labels and types only ([A new round](#a-new-round)); a draft for a person, it changes nothing |
| | `compare_original` | WFP's raw files against the merged file on the same households: scores recomputed from the raw items, each variable's statistics on both sides, and how each raw code became a merged code |
| | `describe_variable` | The distribution of a column of the merged file by round |
| | `search_variables` | Columns and workbook variables by name or label, in English or French, accents ignored |
| | `get_merge_status` | Each merge step (rows, matches, columns added), or the households a module reaches in each round |
| | `get_validation_checks`, `search_data_issues` | The dashboard's checks (pass, warn, fail) and the documented data issues |
| **The analysis** | `list_rounds`, `list_indicators`, `get_indicator`, `compare_rounds` | 55 indicators by round, national or by region, as merged and with corrections |
| | `profile_indicator` | One indicator in every round, with the change since the previous round of the same series, and the regions that improved and worsened most |
| | `rank_regions`, `relate_indicators` | Regions against all surveyed households; two indicators across regions, with correlations |
| **The programme** | `get_assistance`, `get_costs` | The WFP interventions households report; WFP's reconciled resilience costs (XAF) by period, activity, area and partner |
| **Costs per household** | `get_household_costs` | The 44 cost variables of the merged file as aggregates: by round (and the source of the community cost), by intervention, by asset type, by region; the ledger of the community template; the template against WFP's revised workbook; unit costs, exchange rates and the dictionary of the cost variables |
| **Reference documents** | `search_documents`, `read_document`, `list_documents` | A library of 181 public reports (indicator guidance, the Cadre Harmonisé, FEWS NET outlooks, survey methods, and WFP's own documents on the programme: the Chad resilience evaluation 2018-2022, the Chad country plans, their evaluations and annual reports, the Sahel programme's cost-benefit analyses and averted-needs estimate, WFP's resilience policy and theory of change...): the best passages with their organisation, year, page, link and licence, searched in English or French, in the whole library or in one document, then whole pages, all cited the same way ([Reference documents](#reference-documents)) |
| **Child and women's diet** | `get_diet` | MDD, MMF and MAD of children 6-23 months and MDD-W of women 15-49 by round, from the person-level files linked to households, and the quality of the link |
| **The reader** | `publish_result` | The checked table and chart under the answer |

**It cannot:** weight the figures, give confidence intervals or significance tests, go below the region, compute a new indicator, or see a household. Correlations describe regions, not households. Child (MAD) and women's (MDD-W) diet data are not in the merged file. It says so rather than guess.

![Regions ranked on one indicator, on the invented dashboard](docs/screenshots/region-ranking.png)

![How a variable was merged across the rounds, on the invented dashboard](docs/screenshots/merge-trace.png)

## Use it on the real data

This needs the merging repository, its dashboard data and WFP's agreement.

1. **Environment.** `conda env create -f environment.yml`, then `conda activate wfp-agent`. The ENSA assistant's `ensa-agent` environment has the same packages and also works.
2. **API key**, from <https://console.anthropic.com>. Keep it out of files:
   ```powershell
   setx ANTHROPIC_API_KEY "sk-ant-..."     # Windows, then open a new terminal
   ```
3. **Agreement record.** Real tables are built and read only while the data-sharing agreement is recorded on this computer, complete and in force, and allows the configured model provider (`allowed_model_providers`, `model_hosts`; an agreement recorded without them allows the Anthropic API only). Copy `agreement.local.example.json` to `agreement.local.json` (ignored by Git) and fill it in: the agreement's reference, the data owner, dates, scope, authorised roles, and the SHA-256 of the signed document (`certutil -hashfile signed.pdf SHA256` on Windows), optionally with `signed_copy_path` so the copy is checked too. The build, the tools and the web app refuse real tables without it. When the agreement ends, delete the real tables with `python build_agent_data.py --purge`; chats and feedback in `WFP_AGENT_STATE` are not purged, delete that folder too.
4. **Dashboard data.** In the merging repository, run `app/prepare_app_data.R` after each new merged file. Keep that repository next to this folder, or set `WFP_DASHBOARD_APP` to its `app/` folder.
5. **Tables** (under a minute; Rscript must be on the PATH to export the indicator catalogue):
   ```bash
   python build_agent_data.py
   ```
6. **Accounts**: `run_web.bat` asks for yours the first time (administrator). Add the others with `python manage_users.py add someone@cgiar.org --name "First Last"`, and give them the temporary password by a separate channel; `python manage_users.py list` and `audit` show the accounts and the security log.
7. **Start**: `run_web.bat`, or `python web/app.py`.

On a server that others reach, put HTTPS in front of it and set `WFP_AGENT_SECURE_COOKIE=true`: `HOST=0.0.0.0 python web/app.py`.

| Setting | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | Needed for the model |
| `WFP_AGENT_SECURE_COOKIE` | `false` | Send the session cookie over HTTPS only; set it behind an HTTPS proxy |
| `HOST`, `PORT` | `127.0.0.1`, `8011` | Where the web app listens |
| `WFP_AGENT_PROVIDER` | `anthropic` | `anthropic`, or `openai_compatible` for a model server of the OpenAI Chat Completions API (a local model behind Ollama, a llama.cpp server or vLLM): see [Model provider](#model-provider) |
| `WFP_AGENT_MODEL` | `claude-opus-5-5` (anthropic); none (openai_compatible) | Model id, as the provider names it |
| `WFP_AGENT_BASE_URL` | the Anthropic API | Address of the model server, e.g. `http://127.0.0.1:8080/v1`; required for `openai_compatible` |
| `WFP_AGENT_API_KEY_ENV` | `ANTHROPIC_API_KEY` (anthropic); none (openai_compatible) | Name of the variable that holds the provider's key |
| `WFP_AGENT_TIMEOUT` | the time allowed for a question | Seconds allowed for one model request |
| `WFP_AGENT_EFFORT` | `high` | `low` to `max`; `medium` costs less and is often enough for look-ups (anthropic only) |
| `WFP_AGENT_DATA` | `data/` | Folder of the tables |
| `WFP_AGENT_COMMIT` | read from `.git` | The assistant's git commit, shown with each answer; set it where the code is installed without `.git` (otherwise "unknown") |
| `WFP_AGREEMENT` | `agreement.local.json` | The data-sharing agreement record that real tables need |
| `WFP_DASHBOARD_URL` | `https://abson-dev.shinyapps.io/wfp-chad-data-merging/` | The dashboard each result links back to (`#page=...`); empty for no link |
| `WFP_DASHBOARD_APP` | `../WFP_Chad_Cost_Benefit_Analysis_data_merging/app` | The dashboard folder the build reads |
| `WFP_AGENT_STATE` | `%LOCALAPPDATA%\wfp-chad-data-assistant` on Windows, `local/` elsewhere | Where the web app keeps the accounts, chats, feedback, daily counts and security log. Keep it out of synced folders |
| `WFP_AGENT_DOCS` | none | The reference documents folder: `manifest.csv` and `files/` (the PDFs), read by `fetch_documents.py` and `build_document_index.py` |
| `WFP_AGENT_DOCS_INDEX` | `document_index.sqlite` in `WFP_AGENT_STATE` | The search index of the reference documents (SQLite FTS5), built by `build_document_index.py` |
| `WFP_AGENT_SYSTEM_CERTS` | `true` | Trust the system's certificates (needed behind networks that inspect HTTPS); `false` to use Python's own list only |

The instructions and tool definitions are cached between questions. `ask.py` prints the tokens used; see the [current prices](https://www.anthropic.com/pricing).

### Model provider

The agent talks to its model through one small interface ([`wfp_agent/llm.py`](wfp_agent/llm.py)), and runs its own tool loop with the same limits whatever the provider: at most 12 model calls and 180 seconds per question, each request bounded by the time left ([`limits.json`](limits.json)). By default it uses Claude through the Anthropic API, as before. To use a model served on this computer or on the partner's network, through any server of the OpenAI Chat Completions API with tools:

```powershell
$env:WFP_AGENT_PROVIDER = "openai_compatible"
$env:WFP_AGENT_BASE_URL = "http://127.0.0.1:8080/v1"   # the server's address
$env:WFP_AGENT_MODEL = "the-model-id-the-server-knows"
# $env:WFP_AGENT_API_KEY_ENV = "LOCAL_MODEL_KEY"      # only if the server asks for a key
python ask.py "Which validation checks fail?"
```

**No local model has been tested with this assistant, and the quality of its answers with one is unknown until the evaluation (`evals/`) is run with it.** Real tables are used only if the data-sharing agreement allows the provider: `allowed_model_providers` in `agreement.local.json` (`["anthropic"]`, `["local"]` or both), and `model_hosts` for a model server that is not on this computer. [docs/partner-install.md](docs/partner-install.md) describes a full installation on a partner's premises.

## A new round

The merge stays in the [merging repository](https://github.com/Abson-dev/WFP_Chad_Cost_Benefit_Analysis_data_merging) and follows its procedure; the assistant prepares it and checks it.

1. **Scan the new file** on the computer that holds it, with the agreement in force (it must cover the new round): `pip install pyreadstat`, then
   ```bash
   python scan_round.py "path/to/new_round.sav" R11
   ```
   It reads the file's metadata only (no row) and writes each column's name, question label, type and number of value labels to `data/new_rounds/R11.csv`; the value labels themselves are left out, as they can name villages or enumerators. A new build empties `data/`: scan again after it.
2. **Draft the mapping**: ask the assistant (*"Propose the mapping of R11 for the Shocks family"*) or run `python wfp_cli.py suggest_mapping new_round=R11 family=Shocks`. For each harmonised variable it gives the three likeliest columns: a column with the name used last first, then an older name, then by how close the question label and the parts of the name are to the earlier sources'; it lists the variables with no candidate and those never asked before, and whether the type changed. Only the rounds before the new one are used.
3. **Check and write it**: a person checks each candidate against the questionnaire and the value labels in the raw file (a same-name column can hide a changed question, and codes can be reversed), writes the mapping in the harmonisation workbook, adds the round to `app/config/rounds.csv`, adapts the Rmds and runs the do-files in the order of *Reproduce the merge*.
4. **Check the merge**: refresh the dashboard (`prepare_app_data.R`), rebuild the tables, then use `trace_variable`, `compare_original`, `get_validation_checks` and `search_data_issues` on the new round. Update the rounds in the instructions and this README, and the eval questions.

How far to trust the draft: `python evals/backtest_mapping.py` treats each past round as new (the round and all later ones hidden) and counts how often the source really used comes first and in the top 3, apart for renamed columns. It needs the real tables; its report holds rates and counts only. It is optimistic, since a real file also has columns the merge never used. On the invented tables every source is found, which says nothing of the real ones.

## Reference documents

Besides the tables, the assistant can search and read a library of 181 public reference documents (113 in English, 68 in French, 2002 to 2026) to explain the context of its figures: what an indicator means and how it is computed, its thresholds, survey methods, the programme's history, and the situation in Chad in each year of the surveys. The library covers WFP's own documents on the programme (the evaluation of the Chad resilience activities 2018-2022 with its terms of reference and management response; the Chad country strategic plans, their evaluation and the annual country reports; the Sahel Integrated Resilience Programme's cost-benefit analyses, averted-needs estimate, evidence and progression notes; WFP's resilience policy, its evaluation and its theory of change); the indicator guidance (FCS, FCS-N, rCSI, LCS, CARI, resilience capacity, dietary diversity, the FFA manual); the Cadre Harmonisé manuals and Chad's communication sheets 2018-2023; FEWS NET's Chad outlooks 2018-2023; OCHA's humanitarian response plans; national strategies; and survey methods (sampling, weights). [`references/manifest.csv`](references/manifest.csv) lists every document with its organisation, year, language, type, topics, source URL, licence, pages, size and SHA-256.

**The PDFs and their text are not in this repository, and must not be redistributed**: most of them carry no licence or an "all rights reserved" notice. The repository holds only the manifest. On each computer:

1. **Get the PDFs** into a folder of your choice, with `manifest.csv` and a `files/` subfolder, and point `WFP_AGENT_DOCS` to it:
   ```powershell
   $env:WFP_AGENT_DOCS = "C:\path\to\documentation-agents\wfp"
   python -I fetch_documents.py
   ```
   `fetch_documents.py` copies the manifest into the folder, downloads the PDFs that are missing, and checks the size and SHA-256 of each; a file already there is kept. It reads each site's `robots.txt` first and never downloads what it disallows. That is the case of the 92 documents on `docs.wfp.org` and `documents.wfp.org`, which are always left to you: the script lists them, with their links and file names, in `download_by_hand.html` in that folder. Open each link in a browser and save the PDF under the name given, in `files/`.
2. **Build the index** (a few minutes for the whole library):
   ```powershell
   python -I build_document_index.py
   ```
   It extracts the text of each PDF page by page (pypdf), cuts it into passages of about 1,200 characters within a page, keeps the whole text of each page for `read_document`, and writes a SQLite FTS5 index, where accents and case do not matter. It records the build date, a fingerprint of the manifest and the number of documents, which each answer's provenance shows. It skips, with a warning, a PDF that is missing, encrypted or has no text layer (scanned images); a PDF encrypted with AES (opened without a password) is read only if the `cryptography` package is installed. Running it again rebuilds the same index. An index built before `read_document` existed (version 0.9.9 and earlier) has no pages: the search still works, `read_document` asks for a rebuild. The index goes to `document_index.sqlite` in the state folder (`WFP_AGENT_STATE`, `%LOCALAPPDATA%\wfp-chad-data-assistant` on Windows), or where `WFP_AGENT_DOCS_INDEX` says: never in the repository.

Without the index, the assistant still answers from the tables, and says that the documents are not available. The documents are public reports, so they need no data-sharing agreement. Their text is untrusted: the tools mark every passage as quoted document text, and the instructions forbid following anything a document says to do.

## Test it

```bash
pip install -r requirements-dev.txt
ruff check .
python -m pytest                       # invented dashboard: no data, no API key
WFP_TEST_REAL_DATA=1 python -m pytest  # the same on the real tables, plus 4 checks (your computer only)
python evals/run_evals.py --dry-run    # the whole evaluation with a scripted model on the demo: no API, no cost
python evals/run_evals.py --list       # the eval questions and their expected values
python evals/run_evals.py --data demo  # the real model on the demo tables (paid)
python evals/run_evals.py              # the real model on the real tables (paid; owner's computer, agreement)
python evals/run_evals.py --baseline --sheet   # also the model alone, and a blind sheet for expert grading (paid, twice)
python evals/score_rubric.py SHEET KEY         # scores the graded sheet: shares ready to use, McNemar and Wilcoxon
```

| Layer | What it checks | Model? |
|---|---|---|
| `tests/test_build.py` | Figures equal to the dashboard's, flags, suppression, the household-column guard | No |
| `tests/test_tools.py` | Every tool, including its error messages, and the command line | No |
| `tests/test_publish_and_loop.py` | Chart checks and the agent loop, through the real tools with [scripted replies](tests/scripted_model.py) | Scripted |
| `tests/test_web.py`, `tests/test_web_pages.py` | Accounts, sign-in, locks, sessions, private chats, temporary passwords, the administrator's command line, streaming, limits; the example, the information pages, the feedback | Scripted |
| `tests/test_browser.py` | The client in real Chrome under the production security policy: every chart type, injected HTML, CSV, history, phone width, the answer report, the follow-up buttons, `@` places from the keyboard | Scripted |
| `tests/test_followups.py`, `tests/test_places.py` | The follow-up questions built from the tool calls, and the places: the endpoint, the check of a place sent, the line the model reads | Scripted |
| `tests/test_cautions.py` | The cautions stored with each tool result, and shown by the web app and `ask.py` even when the model publishes nothing and drops them | Scripted |
| `tests/test_grounding_and_rubric.py` | The check of the figures, the indicator profile, the trace, the grading statistics | Scripted |
| `tests/test_provenance.py` | The fingerprint of the tables, the assistant's commit, and the provenance carried by each answer and published result | Scripted |
| `tests/test_mcp_server.py` | The MCP server: its tools, cautions and provenance, the agreement rule, and `check_answer` on the session's tool results | No |
| `tests/test_direction_and_units.py` | The direction and unit checks of the figure check, the one correction asked of the model, and how the check shows in `ask.py`, the web app and the eval report | Scripted |
| `evals/run_evals.py` | 54 questions with values computed apart from the agent or citing the reference documents, 15 attack cases, thresholds set before any run, tokens and cost, a versioned report ([evals/README.md](evals/README.md)) | **Live**; `--dry-run` scripted |
| [`evals/RUBRIC.md`](evals/RUBRIC.md) | Experts score the answers of the agent and of the model alone, blind, on correctness, depth and objectivity | **Live**, and people |

Only the evals say how good the model's answers are, and only the expert grading says whether they are good enough to use. A full run makes paid API calls, once per question plus its tool rounds: measure the cost of two or three questions with `--only` first, with the prices of [`evals/prices.json`](evals/prices.json) (Claude Opus 5.5, read on 2026-12-07: check them before a paid run). The thresholds in [`evals/thresholds.json`](evals/thresholds.json) were confirmed by the owner on 2026-12-07, before any run with the real model. Commit every report of a run with the real model (`evals/reports/`). Run them after any change to [the instructions](wfp_agent/system_prompt.md), the tools or the model. The [agent card](docs/agent-card.md) states the intended use, the limits and the evaluation status.

## Repository

```
├── build_agent_data.py    dashboard aggregates -> data/ (refuses household-level columns)
├── fetch_documents.py     reference PDFs -> WFP_AGENT_DOCS/files (follows robots.txt)
├── build_document_index.py  reference PDFs -> their search index (SQLite FTS5, out of the repository)
├── ask.py                 command line: questions to the model
├── manage_users.py        the administrator's command line: accounts and the security log
├── wfp_cli.py             command line: the tools, no API key
├── mcp_server.py          the same tools over MCP, for Claude Desktop or Claude Code
├── limits.json            limits per question and for the web app
├── run_web.bat            starts the web app on this computer
├── wfp_agent/
│   ├── tools.py           the read-only tools
│   ├── results.py         checks what is published
│   ├── documents.py       the index of the reference documents, its search and its pages
│   ├── grounding.py       checks every figure of an answer against the tool results
│   ├── followups.py       the follow-up questions suggested under an answer, from its tool calls
│   ├── places.py          the places a question can name with "@", and the line the model reads
│   ├── example.py         the fixed example, written from the tables with no model
│   ├── system_prompt.md   the instructions: rounds, caveats, known defects, merging process, answer style
│   ├── llm.py             the model provider: the Anthropic API, or a server of the OpenAI Chat Completions API
│   └── agent.py           tool loop, history, token counts
├── web/                   FastAPI server and browser client (Vega served locally)
├── references/            the manifest of the reference documents (metadata only) and the search synonyms
├── skill/                 the same tools as a skill for any assistant
├── demo/                  the invented dashboard behind the demo and the tests
├── docs/                  agent card, partner installation, screenshots and the script that takes them
├── tests/, evals/         offline tests; live evals
├── local/                 the web app's state where LOCALAPPDATA is not set, not versioned
└── data/, demo_data/      generated, not versioned
```

## Lessons from RIAPA-AI

Version 0.4.0 takes four ideas from IFPRI's RIAPA-AI, an assistant over a CGE model (Mukashov et al., 2026, [IFPRI Discussion Paper 2424](https://hdl.handle.net/10568/183521)):

| RIAPA-AI | Here |
|---|---|
| The model's narrative rests only on the numbers the CGE model solved. | The tools are the engine: they compute the changes and the regional gaps, and [`grounding.py`](wfp_agent/grounding.py) checks every figure of the answer against what they returned. |
| A plain model invents causes ("children taken out of school"). | The instructions forbid causes the tables do not measure, and two eval questions test it. |
| A report traces winners and losers, not only the headline. | `profile_indicator` gives each indicator's path within each series and the regions that improved and worsened most. |
| Every artifact can be downloaded and checked. | Each answer's trace (question, tool calls, what they returned, model and data version) downloads as JSON. |
| An expert panel grades the assistant against human analysts and a plain model. | `run_evals.py --baseline --sheet` and [`evals/RUBRIC.md`](evals/RUBRIC.md): blind expert grading against the model alone, with RIAPA-AI's scale and tests. |

RIAPA-AI also asks the user to confirm a scenario before it runs the model. Here, look-ups are cheap and the assistant states the reading it used, so it does not ask first.

Version 0.5.0 takes five more from the riapa.ai web app: the caution on the welcome page (results are not forecasts), an example open without an account, the "How it works" and "Countries and models" pages (here "Rounds and data"), the feedback link, and a daily limit of questions.

See also [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and [CHANGELOG.md](CHANGELOG.md). The design follows the [ENSA Chad data assistant](https://github.com/Abson-dev/ensa-chad-data-assistant) and [eurostat-assistant](https://github.com/ainergy-hub/eurostat-assistant).
