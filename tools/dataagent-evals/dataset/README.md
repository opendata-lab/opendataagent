# DataAgent Evaluation Dataset V2

Evaluation runners accept JSONL records with `schema_version: 2`. This directory
contains the public contract, public examples, and dataset lifecycle tools.

## Required case shape

- identity: `schema_version`, `case_id`, `category`, `case_type`, `suite_tags`
- prompt: `question` or non-empty `turns`
- expectations: `expected_semantics`, `expected_time`, `expected_tools`,
  `expected_sql`, `expected_result`, `expected_answer`
- controls: `limits`, `scoring`, `veto_rules`

The seven scoring dimensions and maximum weights are fixed:

`intent=1`, `ontology_entity=1`, `relation_scope=1`,
`sql_or_tool_call=2`, `result_consistency=2`, `reasoning=2`,
`answer_quality=1`. `total_score` must equal the dimension sum (`10`).

Only successful query tool evidence can satisfy `expected_sql.execution_required`.
SQL displayed in the final answer never counts as execution evidence.

## Writing evaluation cases

- **Fixed numbers.** Ask about a closed period in a verified snapshot. Put the
  correct number and unit in `expected_answer.required_points` and require a veto
  for a wrong or missing number or unit. Use `expected_sql.predicates` to check
  both bounds of the half-open interval, such as `created_at >= '2026-11-01'`
  and `created_at < '2026-12-01'`. The judge applies the veto even if the answer
  repeats the wrong number from the Agent's query output.
- **Live data.** For questions such as this month or the last 30 days, use
  `expected_sql`, `expected_time`, answer points and vetoes to check the query
  method, scope and evidence. Write answer points that work as values change.

`result_consistency` awards up to 2 of the 10 points for agreement between the
answer and the Agent's own query evidence. Set `answer_result_fields` for
deterministic checks and set `allow_empty: true` explicitly when empty query
rows are acceptable. State what the answer should say in that case.

To migrate a V2 dataset, remove `expected_result.reference_query` and the
`reference-sql` tag. Rewrite each case using one of the two patterns above.
Set the empty-result policy explicitly, including cases that previously allowed
empty rows when the reference result was empty or zero. To migrate a dataset
stored in the admin console, export its JSONL, edit it, and import it again.

The [golden example](examples/example-golden-v2.jsonl) includes fixed-number
cases `EXAMPLE_GOLD_011` and `EXAMPLE_GOLD_012`. Load the
[synthetic fixture](fixtures/fixed-number-workflow-publishes.sql) into an empty
`example` schema in a disposable test database, then select those cases with
`--case`. The fixture contains 7 successful and 2 failed publishes inside
November 2026, plus records just outside the interval.

Entries in `expected_sql.tables`, `fields`, `predicates`, and `aggregations`
may be strings or explicit alternative groups such as
`{"any_of": ["is_deleted = 0", "is_deleted != 1"]}`. Equivalent SQL forms
must be declared in case data; runners must not hardcode domain-specific
aliases, predicates, tool names, dataset IDs, or suite tags.

Example datasets are ordinary V2 inputs. Their filenames, case IDs, categories,
and suite tags never alter runner logic. Formal and verification datasets must
use the same runner and metric semantics.

## Commands

Validate and regenerate subsets from a core file:

```bash
python tools/dataagent-evals/dataset/manage.py generate \
  --core /absolute/path/arch-governance-core.jsonl \
  --manifest /absolute/path/arch-governance-manifest.json
```

Convert a V1 source into a V2 file for manual review:

```bash
python tools/dataagent-evals/dataset/manage.py migrate-v1 \
  --input old.jsonl --output migrated-v2.jsonl
```

Migration never overwrites the input. Domain-specific corrections must be made
in the private V2 core before running `generate`.
