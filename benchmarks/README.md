# HENKA controlled benchmark

The suite defines thirty changes across ten mutation families, including six benign
controls and three dynamic-dispatch cases where unresolved analysis is expected.
Source repositories are generated with two immutable commits. Ground truth stays
outside the generated repositories and is never exposed through investigation tools.

Run the development split from the project root:

```bash
uv run python -m benchmarks.runners.run --split development
```

The fixed split groups complete mutation families: 18 development, six validation,
and six holdout cases. The holdout is intentionally not part of ordinary CI or prompt
tuning. Use `--split validation` for candidate selection and `--split holdout` once
for a frozen candidate. `--split all` is available for explicit final audits, but
running it during tuning consumes the holdout's independence.

Results contain expected and actual consumer sets, scenario-level precision/recall,
test/finding expectations, evidence validity, benign false positives, uncertainty,
completion, and latency. Abstentions and failures do not remove expected impacts
from recall. Optional `--mode single-agent` and `--mode multi-agent` use the same
deterministic evidence and the configured `--profile`, with three repeated runs by
default. Both require the AI package and an explicitly configured provider/data
policy; no paid calls are made by the ordinary deterministic benchmark. Record the
same profile and aggregate budget for matched strategy comparisons. Full reports
and per-call usage are saved for human review. Automated source validity and
structural recall do not measure semantic claim support or prove AI superiority.

This is a development benchmark with controlled Python cases, not evidence of
general repository accuracy or superiority over existing tools. Expand with real
historical changes before making broader claims.
