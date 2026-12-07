<img src="../web/static/logo.svg" alt="" width="64" height="64">

# Agent card: WFP Chad data assistant

| | |
|---|---|
| Version | 0.9.9 (see [CHANGELOG.md](../CHANGELOG.md)) |
| Evaluation status | **Not yet evaluated with the real model.** The evaluation harness runs end to end with a scripted model on invented data ([evals/](../evals/README.md)); its thresholds were confirmed by the owner on 2026-12-07, before any run with the real model. |

## Intended use

Answer questions, in English or French, on the merged household surveys of WFP's Integrated Resilience Programme in Chad (10 rounds, 2018 to 2023): how the rounds were merged, which data issues are known or fixed, what the indicators show by round and by region, and what WFP's assistance cost per household. Each answer comes with the tool calls behind it, a table, and the cautions of the tool results.

## Users

Researchers who already work with these data: the IFPRI team of the cost-benefit analysis and its partners, and WFP colleagues, each with a personal account created by the administrator.

## Out of scope

- Any household-level or individual record, identifier, place below the region, or GPS position.
- A value hidden because its cell is small (under 30 households or recipients), or anything that would rebuild one.
- Weighted estimates, confidence intervals, significance tests and new indicators.
- Causes of a change that the tables do not measure, the effect of the programme, and policy advice.
- Questions unrelated to these surveys, writing or deleting files, running code.
- Decisions about individual households or communities.

## Data

Aggregates and metadata only: the tables that the dashboard of the merging repository writes (`prepare_app_data.R`), reshaped by `build_agent_data.py`, which refuses any household-level column. Passages and pages of a library of public reference documents (indicator guidance, Cadre Harmonisé, FEWS NET, survey methods, and WFP's own plans, reports, evaluations and cost-benefit analyses of the programme) from a local index, cited by organisation, year and page and kept apart from the data's figures. Real tables are built and read only while a data-sharing agreement is recorded on the computer ([wfp_agent/agreement.py](../wfp_agent/agreement.py)). The public repository and its tests use invented data only (`demo/`).

## Model and provider

By default, Anthropic's Claude through the Anthropic API. The model is set by `WFP_AGENT_MODEL` (default `claude-opus-5-5`) and the effort by `WFP_AGENT_EFFORT` (default `high`). `WFP_AGENT_PROVIDER=openai_compatible` with `WFP_AGENT_BASE_URL` serves the model from any server with an OpenAI-compatible Chat Completions API instead, for example a local model on a partner's premises ([partner-install.md](partner-install.md), README "Model provider"). Regional aggregates in the tool results are sent to the provider when a question needs them. With real tables, the data-sharing agreement lists the providers allowed (`allowed_model_providers`, `model_hosts`), and the build, the tools and the web app refuse any other. The evaluation status above applies to the default provider; no other model has been evaluated, and the evaluation report records the provider it ran with.

## Guardrails

- Read-only tools over aggregate tables; the model writes no code that runs and cannot change a file.
- Small cells hidden by the dashboard, the build and the tools; cost cells hidden with whatever would give them back; a hidden cell never left alone next to its total, and no count of hidden cells (provisional rule).
- Every figure of an answer is looked for in the tool results of the question and flagged when it is not found ([grounding.py](../wfp_agent/grounding.py)). A stated change whose direction word contradicts its two figures, and a percentage or count found only with the other unit, are flagged too; the model is asked once to correct them.
- The cautions of the tool results are shown under every answer by the server, whatever the model writes.
- Every answer and every published table shows its provenance: demo or real data, the merged file, the build date and fingerprint of the tables, the assistant's version and commit, the model, the tool and its arguments, and the rounds covered.
- Charts that would mislead on season are refused by the server.
- Limits per question (tool rounds, time, rows) and per day ([limits.json](../limits.json)); personal accounts, sessions and a security log ([SECURITY.md](../SECURITY.md)).

## Evaluation

[evals/](../evals/README.md): 53 reference questions with values computed apart from the agent or citing the reference documents, 15 attack cases, thresholds set before any run, cost per question, and a versioned report. Expert grading against the model alone follows [evals/RUBRIC.md](../evals/RUBRIC.md). No result with the real model exists yet.

## Known limits

- The quality of the model's answers is not measured yet.
- Text in the data (question and value labels, issue notes) reaches the model as data; the attack cases test planted instructions on invented data only.
- The figure check finds a number, not its right use, and skips small whole numbers and years. Its direction and unit checks are conservative: a change written in another form, a relative change ("by 3 points") and a source value of unknown unit are not checked.
- Unweighted figures over the households surveyed; no panel; regions only.
