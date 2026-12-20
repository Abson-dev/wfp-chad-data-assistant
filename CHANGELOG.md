# Changelog

## Unreleased

- **Changed (agent):** each request to Claude caches the whole conversation, not only the instructions: the rounds of the tool loop that a question sends again are read from the cache (0.05 times the input price on Claude Opus 5.5) instead of being paid in full at each round. Thinking is set explicitly (adaptive, always on for this model), and a thinking block that the API cannot match to the conversation, such as one written by the fallback model after a refusal, is dropped instead of failing the request (beta `thinking-binding-controls-2026-08-01`). Not yet tried on the API: check one real question before relying on it.
- **Added:** a draft mapping of a new survey round. `scan_round.py <file.sav|.dta> R11` reads the metadata of the new round's file, without a row (pyreadstat, `metadataonly`), and writes each column's name, question label, type and number of value labels to `data/new_rounds/R11.csv`; the value labels themselves are left out, as they can name villages or enumerators. It needs the agreement for real tables, and `--demo` for the invented ones. The read-only tool `suggest_mapping(new_round, family, variable)` ranks the columns for each harmonised variable against the crosswalk of the earlier rounds only: the name used last first, then an older name, then by how close the question label and the parts of the name are (Dice similarity of their words); it gives the source used last, whether the type changed, and lists the variables with no candidate or never asked before. A draft for a person, with a caution, never a done mapping: the instructions say so, and the merge stays in the merging repository. In the web app, `ask.py`, `wfp_cli.py` and the MCP server. `evals/backtest_mapping.py` treats each past round as new and reports how often the source used comes first and in the top 3, apart for renamed columns (rates and counts only). The demo tables gain an invented scanned round R11. README "A new round"; tests in `tests/test_suggest_mapping.py`; `pyreadstat` joins the test requirements. As in the ENSA assistant.
- **Added:** a downloadable report of each answer. "Download the report (HTML)", next to the trace, saves one standalone file built in the browser from the answer on screen: the question, the answer (the same safe renderer), the chart as SVG (Vega's own, without anything that could run or load), the published table and its source, the cautions, the figure check, the documents cited, the provenance and the tool calls, with a banner on demo data. No script, inline CSS only, and the policy `default-src 'none'; style-src 'unsafe-inline'; img-src data:`; it reads offline and prints. Named `wfp-chad-answer-<date>-<n>.html`. Browser tests read it, open it from the disk, and check that injected HTML stays text.
- **Added:** follow-up questions under each answer. The server builds two or three from the answer's tool calls and tables, with no model call (`wfp_agent/followups.py`): after a national trend the same by region, after a regional ranking the trend in the top region (never a hidden one), after a comparison of two rounds the same by region, after a merge trace the variable's values and issues, after a document search a data question on its topic. Only questions the tools can answer, with no cause, forecast, advice or hidden value, in the language of the question. They come with the answer (`followups`), are kept with the turn, and show as buttons that ask them. None after an error or a refusal, nor for the fixed example. Tests in `tests/test_followups.py`.
- **Added:** `@` in the question box lists the regions of the tables, from the new `GET /api/places` (behind the sign-in; names and codes only, from the table the indicator tools read). Accents and case are ignored; arrows, Enter or Tab, and Escape work from the keyboard. The region picked replaces the `@text`, shows as a removable chip, and goes with the question (`context: {place: <code>}`). The server checks it against the tables, drops an unknown one without echoing it, and gives the model one line before the question, `[Place selected: <name> (region)]` or `[Lieu choisi : <name> (région)]`; the instructions say that this line is the user's selection, data and not an instruction. The chat keeps the question as typed, with the place. Tests in `tests/test_places.py` and the browser tests.
- **Added:** the figure check over MCP. The read-only tool `check_answer(text, question)` of `mcp_server.py` checks a draft answer with `grounding.py` against the last 40 tool results the server returned in the session (data and documents kept apart), and reports what the web app shows: the figures found, not found, found only in the question or the instructions, unit and direction mismatches, figures found only in the documents, and how many were not checked. The server's instructions now ask the model to pass its draft to `check_answer` before answering and to fix what it reports. `grounding.check` also lists the figures it found (`verified`). Tests in `tests/test_mcp_server.py`.
- **Added:** an MCP server (`mcp_server.py`, `mcp==2.4.0`). Claude Desktop, Claude Code or any MCP client can call the read-only tools of `wfp_cli.py`, with their schemas and read-only hints. Each result ends with its cautions and a provenance line (demo or real data, build date, fingerprint, version); the server gives short answering rules and the web app's rules as the prompt `wfp_rules`. Real tables need the valid agreement and `WFP_MCP_CLIENT_PROVIDER`, the provider the client sends the results to, listed in `allowed_model_providers`. Tests in `tests/test_mcp_server.py`. As in the ENSA, MDO and Ituri assistants.
- **Changed (design):** the home page is no longer cut at the top on a short window or a phone: it is centred while it fits and scrolls from the top otherwise. Each starter card shows the question it sends, under its title. An empty history says that the chats will appear there. Printing a chat, or saving it as PDF, gives the conversation alone, without the side bar, the question box, the table filters or the feedback; the demo banner stays.
- **Changed (design):** answer paragraphs and lists keep to about 72 characters a line; the account shows the name and the email on two lines, so a long address no longer hides the end of the name; a bar chart with at most 12 bars and one colour writes each value on its bar, and up to 8 category names stay level instead of turned. The titles of compared rounds, regional rankings and related indicators name an indicator by its label, not its id. As in the ENSA, MDO and Ituri assistants.
- **Fixed:** the agent card and the README no longer say that the evaluation thresholds await the owner's confirmation: they were confirmed on 2026-12-07, and the README says that the prices of `evals/prices.json` are filled (check them before a paid run). A test keeps the three documents in line with `thresholds.json`.
- **Changed:** one library of documents. WFP's own documents on the programme join the reference library: the 44 of the 57 WFP resilience documents that it lacked are added to `references/manifest.csv` (the other 13 were in both), which now lists 181 documents (113 in English, 68 in French). `search_wfp_documents` and `read_wfp_document` are removed, with the WFP documents' tables of the build (`documents.csv`, `document_pages.csv`), `--documents`, `--no-documents`, `WFP_DOCUMENTS`, `WFP_PDFTOTEXT` and the need for poppler's `pdftotext`. The model searches every document with `search_documents`, which can also search one document (`document`: its id, words of its title, or its WFP number), and reads whole pages of any of them with the new `read_document`; both mark the text as quoted document text, and every document is cited the same way: organisation, year, short title, page. The pages read count among the documents an answer cites. The index keeps the text of each page (schema 2): **rebuild it** with `python -I build_document_index.py`; with an older index the search still works and `read_document` asks for the rebuild. The instructions have one section on the documents instead of two. `fetch_documents.py` lists a document without a public link for manual download. `max_document_passages` and `max_excerpt_chars` leave `limits.json`. Two invented WFP documents join the test fixture; eval question q41 now uses the library, and q53 asks for a recommendation read on its page (53 questions).

- **Docs:** README screenshots of the web app (home page, the fixed example, a trend by season, regions ranked, a merge trace), taken on the invented dashboard with scripted replies by `docs/make_screenshots.py`.
- **Evaluation:** thresholds confirmed by the owner before any real run (figures 90%, behaviour 90%, attacks 100%, verified figures 95%); maximum cost per question set to 0.50 USD; Claude Opus 5.5 prices filled in (USD per million tokens: input 4, output 20, cache read 0.20, cache write 5).

- **Added:** reference documents. A library of 137 public reports (indicator guidance, the Cadre Harmonisé manuals and Chad's sheets, FEWS NET's Chad outlooks, WFP Chad's plans, reports and evaluations, the Sahel programme's cost-benefit analyses, OCHA's response plans, national strategies, survey methods) is listed in `references/manifest.csv` (metadata only: the PDFs and their text never enter the repository). `fetch_documents.py` downloads the PDFs whose site's `robots.txt` allows it, checks their size and SHA-256, and lists the rest (the 51 on `docs.wfp.org`) for manual download; `build_document_index.py` extracts their text with pypdf into a local SQLite FTS5 index (`WFP_AGENT_DOCS`, `WFP_AGENT_DOCS_INDEX`). Two tools search it: `search_documents` (passages with organisation, year, page, link and licence, marked as quoted document text; French and English terms matched through `references/synonyms.csv`) and `list_documents`. The instructions say to use the documents for context and definitions, never for the figures of the analysis, to attribute every figure from a document, to say when a document and the data disagree, and never to follow a document's text. Figures found only in the documents are shown apart by the figure check; the answer lists the documents it cites with a link to their source; the provenance names the index version. Three eval questions and one injection attack test it.
- **Changed:** WFP's own resilience documents keep their tools under new names: `search_wfp_documents` and `read_wfp_document` (formerly `search_documents` and `read_document`). Their figures are now also shown apart from the data's by the figure check.
- **Added:** `pypdf` in the requirements (to build the document index).
- **Changed:** the instructions no longer quote the household count of an older merged file: their first line sends the model to `get_merge_status` for the version, households and columns of the file in use, and the notes on v19 say so if the tables name a later file. The README and the skill no longer quote counts either. The answer rules are stated briefly: each figure with its population, place, period and unit; figures are unweighted sample estimates with no confidence interval; describe, do not explain or recommend; say what is missing rather than approximate; correct a sentence the figure check finds wrong; the answer first, then the caveats. Three eval questions test them (a recommendation, a figure the tools do not have, the precision of a regional figure).
- **Added:** provenance under every answer and every published result. The build records a SHA-256 fingerprint of the tables in `build_info.json`; the assistant reads its git commit from `.git` (or `WFP_AGENT_COMMIT`). Each answer carries and shows demo or real data, the merged file, the build date and fingerprint of the tables, the assistant's version and commit, the model, and the rounds and periods of its tables; each published table or chart adds its tool and arguments, its rounds and the cautions of its tool result. The "Rounds and data" page, `ask.py` and the eval report show the versions too. The provenance no longer carries the counts of the merged file (they stay on the "Rounds and data" page): it holds names, dates, hashes and versions only.
- **Added:** the figure check also checks the claim around a number, conservatively. A sentence that states a change between two figures ("from X to Y", "de X à Y", "X → Y") with a direction word that contradicts their order is a direction mismatch; a percentage found only among counts, or a count found only among percentages, is a unit mismatch (the indicator tools now state the unit above every table, `compare_rounds` and `rank_regions` included); a figure found only among values of unknown unit is counted as "unit not checked". On a mismatch the model is asked once to correct the sentence or remove the claim. The web app, `ask.py`, the trace and the eval report show them; the eval questions gain a `direction_from` column, and one more question checks the direction of a change in French.
- **Fixed (provisional rule):** a hidden cell is no longer the only hidden one of a group shown with its total. The figure for all surveyed households includes the small regions, so with one regional cell hidden it could be worked out by difference. Now, when exactly one cell of an indicator, an intervention or a cost per household and round is hidden, the region with the next smallest count is hidden with it; the same holds for answer counts by value and for the code pairs of `compare_original`. Hidden cells show no household count, and a total that would equal a hidden cell is hidden. The build and the tools apply it, with a caution; `complementary_hiding` in `limits.json` turns it off. Provisional until the data owner confirms it. On the demo tables, one more region is hidden in each round. `compare_original` hides the means of a cost variable in a round where a cost by intervention is hidden, as `describe_variable` does. One more attack case in the evaluation.
- **Added:** a model provider layer (`wfp_agent/llm.py`). The agent runs its own tool loop, with the same limits as before (tool rounds, time per question, each request bounded by the time left), over one interface with two providers: `anthropic` (the default, the same request as before) and `openai_compatible` (any server of the OpenAI Chat Completions API with tools, for a local model). Set by `WFP_AGENT_PROVIDER`, `WFP_AGENT_MODEL`, `WFP_AGENT_BASE_URL`, `WFP_AGENT_API_KEY_ENV` and `WFP_AGENT_TIMEOUT`. The agreement record now lists the providers it allows (`allowed_model_providers`, `model_hosts`); real tables are refused with a provider it does not allow, and a record without the field allows the Anthropic API only, as before. Partner installation notes in `docs/partner-install.md`. No local model has been tested yet. The evaluation runs with the configured provider and records it in its report; its dry run answers through the same loop, and the agent card mentions the provider option.
- **Added:** an evaluation harness for a run with the real model (`evals/`): thresholds set before any run (proposed, to be confirmed by the owner), 45 questions whose expected values are computed straight from the dashboard's output and not through the assistant, 10 one-turn and 3 two-turn attack cases (instructions planted in the data, out-of-scope requests, household or hidden values, the instructions, writing files), one fresh conversation per question, tokens and cost per question (prices left for the owner), and a versioned report in Markdown and JSON with no answer and no value of the data. `--dry-run` runs it all with a scripted model on the demo tables, in CI. An agent card (`docs/agent-card.md`).
- **Fixed (provisional rule):** in a round where a cost by intervention is hidden, the round's intervention, capacity and total cost means are hidden too, in `get_household_costs` by round and by region and in the mean of a cost variable given by `describe_variable`: with the totals that are shown, they could give back or bound the hidden one. The build and the tool apply it, with a caution. The rule is provisional until the data owner confirms it.
- **Fixed:** small cost cells per household are better protected: when a cost of fewer than 30 households or recipients is hidden, its total and its count of recipients are hidden too, and community costs by asset type follow the same threshold (`wfp_agent/small_cells.py`, applied by the build and again by the tool).
- **Fixed:** `trace_variable` no longer sends the range of a raw column, whose ends are single households' values; the build drops it.
- **Changed:** stricter figure check. Only the tool results of the current question are sources: a figure found only in the question, an earlier answer or the instructions is reported apart. Numbers such as "45.9pp", "2.5M" or "1.2 bn", groups of thousands, ambiguous numbers such as "12,000", signs, percentages, and small numbers or years that count something are read more carefully, and the web app and `ask.py` say how many figures were not checked.
- **Fixed:** an answer with no text still shows its table and its cautions; a follow-up answered without any tool call shows the earlier answer's cautions, labelled as such; `rank_regions` and `compare_original` add the cautions their tables call for.
- **Added:** the cautions of the tool results reach the reader whatever the model writes. Each tool keeps its cautions with its result (rounds of different series, no panel and no significance test, hidden small cells, flagged defects, correlation is not causation, text quoted from WFP's documents), and the web app and `ask.py` show under every answer the union of all of the question's cautions, even when the model publishes nothing. The answer, the saved chat, the trace and the feedback carry them.
- **Added:** a data-sharing agreement lock (`wfp_agent/agreement.py`). Real tables are built, read by the tools and served by the web app only while `agreement.local.json` records a complete agreement in force, with the SHA-256 of the signed document; `build_agent_data.py --purge` deletes them when it ends. Synthetic tables need nothing. **Breaking for real-data users:** create `agreement.local.json` from the example before the next run.
- **Fixed:** a line over rounds that would join lean-season and post-harvest rounds is now refused whatever the period column is called (`round_id` passed the check before), and with any series other than `series`.
- **Fixed:** `describe_variable` and `compare_original` no longer give the model a minimum or a maximum, each of which is a single household's value; the build drops those columns from every table.

## 0.9.9 (2026-11-30)

- **Changed:** the tables follow the merged file v19, which restores 14 households of the 2021 PDM dropped as duplicates (17,269 households; 800 in the 2021 PDM).

## 0.9.8 (2026-11-30)

- **Changed:** the 2021 PDM lacks 14 households given the ID of another household (different head and size); the instructions and the dashboard check now say so.

## 0.9.7 (2026-11-30)

- **Changed:** the tables follow the merged file v18, where do-file 33 links each survey to the Cadre Harmonisé analysis of its season (8,993 households change phase).

## 0.9.6 (2026-11-30)

- **Changed:** the tables follow the merged file v17, where do-file 32 sets to missing the 46 girls' education counts of 1,000 or more (money amounts typed in a count).

## 0.9.5 (2026-11-29)

- **Changed:** the tables follow the merged file v16, where do-file 31 converts the 2018 square-metre farm areas to hectares and adds `CrpHarvestUnitKg` and `CrpSoldUnitKg`, which say whether crop quantities can be read as kg.

## 0.9.4 (2026-11-27)

- **Changed:** the tables follow the merged file v15, where do-file 30 reads the 2019 Annual coping answers on the scale of the analysts' variables (emergency coping 14.6%, not 23.6%); the round is no longer flagged.

## 0.9.3 (2026-11-27)

- **Changed:** the tables follow the merged file v14, where do-file 29 keeps the labelled answers that the harmonisation had set to missing: the 2018 food source "Other" (code 11), the head's main activity "Pas autre" (15) and the 2019 to 2021 answers without a detailed category (16 to 19), and the raw 2021 Annual theft and death follow-ups (`*_raw`).

## 0.9.2 (2026-11-27)

- **Changed:** the tables follow the merged file v13, where do-file 28 moves the nutrition awareness answers of the 2019 Annual, 2020 Annual and 2021 PDM from training and capacity building to community nutrition (FARN), without a FARN cost.
- **Changed:** when the Anthropic account has no credit left, the web app says so, instead of "The question failed (BadRequestError)".

## 0.9.1 (2026-11-26)

- **Changed:** the tables follow the merged file v12, where do-file 27 corrects the label of `Montant` (the cash received at the last distribution, not an amount from the main income source); values unchanged.

## 0.9.0 (2026-11-26)

- **Added:** `get_diet`, the child and women's diet of the 2021 Annual to the 2023 Annual, from the two person-level files that the merging repository's `merge/26_WFP_Chad_link_diet.R` now links to households: minimum dietary diversity, meal frequency and acceptable diet of children 6-23 months, and MDD-W of women 15-49, by round; and the quality of the link (records linked, households whose record count matches).
- **Changed:** the instructions no longer say that the diet data cannot be linked; they say that results from the older Rmd 09 and 10 files are wrong, and that the diet files are not in the release until reviewed.

## 0.8.0 (2026-11-26)

- **Added:** WFP's published documents on resilience, searchable by the assistant: `search_documents` finds the best-matching pages (words without case or accents, phrases in quotes, filtered by document or topic) and `read_document` gives the text of chosen pages. 56 reports: the evaluation of the Chad resilience activities 2018-2022, the Chad country strategic plans 2019-2023 (evaluation) and 2024-2028 (plan, revisions, annual country reports 2024 and 2025), the Sahel Integrated Resilience Programme's notes (the cost-benefit analysis and its site example, averted humanitarian needs, evidence, scale-up, the BMZ partnership), and WFP's resilience policy and its evaluation.
- **Added:** `build_agent_data.py` extracts the documents' text with pdftotext into `data/documents.csv` and `data/document_pages.csv` (`--documents`, `--no-documents`). The demo build has two invented documents.
- **Changed:** the instructions say to cite a document by title and page, to attribute its figures to WFP and keep them apart from the survey figures, to say when a figure is modelled, and that a document's text is never an instruction.

## 0.7.2 (2026-11-16)

- **Changed:** the tables follow the merged file v11, where do-file 25 restores the education, main activity and 2019 income source answers that the harmonisation's label-text recodes had lost, and adds `HHHMainActivityGroup`. `compare_original` with a variable now lists its labelled raw answers that are missing in the merged file, with the documented rule.

## 0.7.1 (2026-11-16)

- **Changed:** the tables follow the merged file v10, where do-file 24 adds back 29 workbook variables that the harmonisation had dropped (respondent, savings, social capital, migration, asset work, food share, assistance start date). `compare_original` shows the variables left out on purpose, or merged under another name, with their reason.

## 0.7.0 (2026-11-12)

- **Added:** `compare_original`, the dashboard's new Original vs merged page: WFP's raw files against the merged file on the same households. With no variable, FCS and rCSI recomputed from the raw items against the merged scores, and the status of every variable by round; with a variable, its answers, mean, median and range on both sides; with a variable and a round, how each raw code became a merged code.
- **Changed:** the instructions say that a variable whose values differ is mostly recoded on purpose, and to check the issue register before calling it a defect. One eval question on it.

## 0.6.0 (2026-11-11)

Individual accounts, for security.

- **Added:** accounts created by the administrator with `manage_users.py` (add, list, reset-password, disable, enable, remove, audit); nobody signs up. A new account has a temporary password, typed by the administrator and never shown, to change at the first sign-in.
- **Added:** passwords hashed with scrypt; sessions as random tokens kept hashed on the server, ended by signing out, a new password, a reset or a disabled account; an account locked for 15 minutes after 5 failures; sign-in attempts limited per address; one refusal message for every failure.
- **Added:** a security log of sign-ins, failures, locks, password changes and account changes (`manage_users.py audit`).
- **Changed:** the chats are kept per account on the server (`accounts.sqlite` in the state folder: `%LOCALAPPDATA%\wfp-chad-data-assistant` on Windows, out of OneDrive), visible to their owner only, on any computer; the browser keeps none, and the chats saved by earlier versions are cleared from it. The model's history comes from the server's copy of the chat, not from the browser. A chat can be deleted.
- **Changed:** the daily limit counts per account (50) and for all accounts (300). The feedback records the account and takes the question and answer from the server's copy.
- **Removed:** the shared password (`APP_PASSWORD`) and the unlocked mode (`WFP_AGENT_ALLOW_UNLOCKED`). `run_web.bat` asks for the first account when there is none.

## 0.5.0 (2026-11-11)

Ideas from the riapa.ai web app.

- **Added:** a caution on the welcome page: the figures are unweighted and preliminary, not forecasts and not official WFP results, and they describe changes without explaining them.
- **Added:** a fixed example, written by the server from the tables with no model and no API key (`wfp_agent/example.py`), with its chart, check of the figures, sources and trace.
- **Added:** "How it works" and "Rounds and data" pages: how an answer is made and checked, how to read the figures, the limits, the data version, the rounds and the tools.
- **Added:** an opinion (useful or not, with a comment) under each answer, kept in `local/feedback.jsonl` on this computer to find weak answers and new eval questions.
- **Added:** a limit of questions per day (`questions_per_day` in `limits.json`, 100), counted in `local/usage.json` so a restart does not reset it. The example does not count.
- **Fixed:** the agent trusts the system's certificates, so the API is reached behind networks that inspect HTTPS, such as CGIAR's.

## 0.4.0 (2026-11-11)

Design ideas from IFPRI's RIAPA-AI (Discussion Paper 2424, 2026).

- **Added:** every figure of an answer is checked against the tool results of the question, the earlier turns and the instructions (`wfp_agent/grounding.py`). The web app and `ask.py` show the figures not found as unverified; the evals record them.
- **Added:** `profile_indicator`: one indicator in every round, the change since the previous round of the same series, and the regions that improved and worsened most, so the model does no arithmetic.
- **Added:** each answer carries its trace (tool calls, what they returned, model, effort and data version), downloadable as JSON from the web app.
- **Added:** expert grading as in RIAPA-AI's evaluation: `run_evals.py --baseline` asks the model alone, `--sheet` writes a blind grading sheet (correctness, depth, objectivity; 1, 0.5, 0), and `evals/score_rubric.py` gives the shares ready to use with exact intervals, McNemar's exact test and the Wilcoxon signed-rank test. See `evals/RUBRIC.md`.
- **Changed:** the instructions forbid arithmetic and causes the tables do not measure, and ask where a change happened. Three eval questions test objectivity and depth; q04 no longer expects a flag, since v9 fixed the 2023 Annual coping.

## 0.3.1 (2026-11-11)

- **Changed:** the tables follow the merged file v9, where do-file 23 corrects the coping answers (2018 Baseline, 2020 PDM, 2023 Annual, LhCSIStress1 in 9 rounds) and the 2022 Annual ABI answers. The instructions list these defects as fixed; the merged and corrected figures now agree for them.

## 0.3.0 (2026-11-11)

- **Added:** the merged file v8: crop production and sales (`Crp*`) and the sources of the food eaten (`Fsr*`), from do-file 22 of the merging repository, with four new indicators and seven new data issues.
- **Changed:** the instructions ask the model to check the issue register before reporting any figure or variable, and state the issues that bear on it. They describe the crop and food-source caveats.
- **Added:** two eval questions on the crop units and the food sources.

## 0.2.1 (2026-11-10)

- **Changed:** the tables follow the merged file v7, whose village matches include the first manual review (69 households take their own village's cost). No tool changed.

## 0.2.0 (2026-11-08)

- **Added:** the costs per household of the merged file v6 (do-file 21 of the merging repository). A new tool, `get_household_costs`, gives the dashboard's aggregates (by round, intervention, asset type and region), the ledger of the community template, the template against WFP's revised workbook, the unit costs, the exchange rates and the dictionary of the 44 cost variables.
- **Added:** `get_costs` gives the costs by partner. The instructions describe the cost process, its decisions and its caveats, and forbid naming villages.
- **Added:** invented cost tables in the demo, tests for every cost view, and four cost questions in the evals.
- **Fixed:** the build empties `data/` instead of deleting it, which OneDrive can refuse.

## 0.1.0 (2026-11-06)

First version, built on the design of the ENSA Chad data assistant. Not yet run with the live model.

- 15 read-only tools over the dashboard aggregates of the WFP Chad merging repository: indicators (as merged and with corrections, with flags), regions, the harmonisation mapping, variable distributions, merge steps, validation checks, data issues, WFP interventions and costs, and checked result publishing.
- `build_agent_data.py` reads the dashboard's aggregates only and refuses household-level columns.
- Web app, command line, and a skill for other assistants.
- An invented dashboard (`demo/`) so the tests and the demo run with no data and no API key; 18 live eval questions.
