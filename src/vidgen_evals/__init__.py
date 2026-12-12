"""Eval framework (plugin): run suites of briefs through the core under a configuration, score the results
automatically (LLM judges for the screenplay, shots, keyframes, characters, props and locations, plus cost,
latency, length and failures), compare runs and gate regressions.

Like every plugin it only imports vidgen.app, vidgen.config and vidgen.llm. Each eval run gets its own
workspace (core database + media), so evals never touch production data and runs never interfere.
"""
