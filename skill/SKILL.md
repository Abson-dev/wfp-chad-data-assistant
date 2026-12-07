---
name: wfp-chad-data
description: Answer questions about the merged WFP Chad resilience surveys (10 rounds, 2018 Baseline to 2023 Annual) and how they were merged. Use for FCS, rCSI, LCS, HDDS, ABI, shocks, assets, markets, crop production and sales, food sources and the other 2026 modules by round or region; for how a variable was merged, its source column and agreement with the raw value; for validation checks and data issues; for WFP interventions and programme costs; and for the cost of WFP's assistance per household (community costs by asset type, household-level interventions, the ledger and the cost rules).
metadata:
  version: "0.1.0"
---

# WFP Chad data

Read `../wfp_agent/system_prompt.md` first: it holds the rules for reading the data and for answering. Every figure must come from a tool result. Never open the merged file or any household file. Do no arithmetic: take changes, gaps and rankings from `compare_rounds`, `rank_regions` and `profile_indicator`. Explain a change only with what the tools show (season, regions and households surveyed, flags, documented issues), never with causes they do not measure.

Run the tools from the root of this repository, in the `wfp-agent` (or `ensa-agent`) conda environment:

```bash
python wfp_cli.py list
python wfp_cli.py trace_variable variable=rCSIBorrow
python wfp_cli.py describe_variable variable=HHHSex round_id=R10
python wfp_cli.py search_variables term=sécheresse
python wfp_cli.py get_merge_status module=Markets
python wfp_cli.py get_validation_checks status=fail
python wfp_cli.py search_data_issues keyword=coping
python wfp_cli.py get_indicator indicator=fcs_pb rounds="R08,R10"
python wfp_cli.py rank_regions indicator=shk_any12m round_id=R10
python wfp_cli.py profile_indicator indicator=lcs_em
python wfp_cli.py get_costs table=reconciliation
python wfp_cli.py get_household_costs view=by_round round_id=R10
python wfp_cli.py get_household_costs view=items keyword=lean
python wfp_cli.py get_household_costs view=ledger
```

The tables come from `python build_agent_data.py`, which reads the dashboard data of the merging repository. If a tool says a table is missing, ask the user to rerun the dashboard's `prepare_app_data.R` and then the build.

There is no `publish_result` in a shell: show the relevant rows as a table in your answer. Nor is there the automatic figure check: before answering, check yourself that each figure is in a tool result, that each stated change goes the way its word says, and that each figure keeps the unit of its source (a share stays a percentage, a count a count). Quote the version and counts of the merged file from `get_merge_status`, not from memory.

The figures are unweighted, and regional results are shared under WFP's agreement: keep them out of anything public.
