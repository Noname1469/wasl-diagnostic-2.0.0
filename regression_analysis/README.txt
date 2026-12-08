Regression trace analysis, 2026-12-08

Scope: all 189 initially successful Self-Refine trajectories; 121 final regressions, 68 preserved successes, 627 candidates. No new model or EVM runs.

Open case_review.html for the 121 case dossiers. regression_cases_121.csv contains one row per final regression, onset and selected rounds, original/selected oracle commands, recorded errors and explanations. reason_counts.csv is the aggregate table. The JSON dossiers retain candidate responses and execution evidence. Syntactic command differences are NOT counts of lost semantic properties.

Coding: F1 JSON parsing; F2 unsupported command/arity; F3 schema/type; F4 ABI/call validation; F5 undefined saved reference. For format-valid artifacts: runtime argument handling (R3), unexpected revert (R1), false assertion (R2) on positive variants; O1 only when positive variants pass and the target violation is not detected. Categories are mutually exclusive under this precedence. All messages are preserved. Selected category and first-failure category may differ.

Only three cases isolate lost target discrimination: two replace a fixed rounding oracle (expected 4) with caller equality; one replaces transfer(17) with transfer(0). Other failures can leave assertions unreachable, invalidate their setup, introduce false expectations, or prevent execution entirely. Nine artifacts insert an unguarded reverting transaction before the expected-revert check. Two retain original checks but add a failing operation/test.

Onset is the first unsuccessful revision after candidate zero (an authored successful seed). It occurs at rounds 1/2/3 in 113/7/1 final regressions. None of these 121 recovers; three of the other 68 trajectories do recover from intermediate failure.

Reproduce using the separately supplied extracted evidence archive:
python analyze_regressions.py --traces PATH/TO/regression_traces --out analysis_output
The full source trace archive is separate to avoid duplicating evidence. Extraction provenance and SHA-256 are in that archive. VALIDATION.json records a separate recount from original row records.

Interpretation: post-hoc assisted coding, not independent human adjudication. This establishes observed proximal failures; causal effects of critique, stopping, and selection require ablations. Repeated tasks and ancestry are not independent contracts.

Download and extract regression_traces.zip from the repository root. It contains all selected source responses, candidates, model-call records and public/hidden execution evidence for the 189-trajectory cohort (including 121 final regressions). See ANONYMIZATION.txt and PUBLICATION_MANIFEST.csv inside it.
