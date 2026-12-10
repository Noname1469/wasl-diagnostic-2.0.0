# When Language Models Revise Smart-Contract Tests: Recovery, Regressions, and Cost

Recorded analysis data and manuscript for an exploratory comparison of bounded JSON/EVM test-generation procedures for Solidity contracts.

## Scope

This is an **analysis-reproduction package**, not a self-contained model/EVM rerun. It contains 6,120 natural-generation rows, 3,024 recovery pairs, and 549 representation-transfer rows. Transfer has no execution endpoint. Post-hoc expert review covers all 204 requirement--variant pairs; generated tests and critic judgments were not independently adjudicated. Success refers to authored executable contrasts, not full semantic correctness.

## Reproduce the analysis

Use Python 3.12+ in a separate environment:

```sh
python -m pip install -r requirements.txt
python scripts/verify_statistics.py
python scripts/plot_results.py
```

The plotting notebook is included as `analysis_figures.ipynb` and can be uploaded to Google Colab. Its embedded inputs are SHA-256 verified.

- `data/`: recorded row outcomes, paired recovery data, summaries and attributed costs.
- `figures/`: vector PDF/SVG figures and PNG previews.
- `manuscript/`: Springer Nature article sources, bibliography and compiled PDF.
- `provenance/configs/`: frozen scientific settings, model revisions and planned matrix.
- `provenance/source/`: original modules inspected during review; not a runnable standalone experimental engine.
- `literature/`: targeted-review decision records and query provenance; no claim of exhaustive screening.

The complete original contract workspace, model weights and runtime dependencies are not included. Selected raw physical receipts and contract fixtures are included in the regression evidence archive. Complete experimental reruns require these additional artifacts. The public study configuration omits a non-scientific conversational execution-authorization field; experimental settings are retained.

## Interpretation

Ancestry-cluster means give equal weight to 18 clusters. Repeated requirements and seeds are not independent contracts. Paired comparisons use a nine-test Holm family. Clean-start preservation depends on stopping and selection rules. Attributed procedure costs must not be summed as unique physical costs.

## Anonymized review copy

The anonymous review download contains no Git history. Project labels, account links and the notebook filename have been anonymized. Scientific data tables are unchanged. Author-defined artifact identifiers are retained for analysis joins. Original rights notices for third-party template files are retained.

## Licence

Original project code and authored repository material are released under the [MIT License](https://anonymous.4open.science/r/test-generation-repair-BD4E/LICENSE). Third-party Springer template files retain their original licence; see [THIRD_PARTY_NOTICES.md](https://anonymous.4open.science/r/test-generation-repair-BD4E/THIRD_PARTY_NOTICES.md). Model weights and upstream contracts are not distributed or relicensed here.

Anonymous review repository: https://anonymous.4open.science/r/test-generation-repair-BD4E/

## Regression revision — 2026-12-08

The manuscript now includes Table 3, trace-based examples and Appendix E. `regression_analysis/` provides every case explanation, CSV tables, JSON dossiers, an HTML review and the extraction/analysis script. `regression_traces.zip` contains the complete selected evidence for 189 initially successful Self-Refine trajectories: 121 final regressions and 68 preserved successes, 627 candidates, 935 model-call records and 578 public/hidden evaluations. All 10,671 selected original evidence files are included, with anonymization documented by original/published hashes.

Recorded final failures: 86 formal invalidities, 32 positive-variant failures, three isolated target-discrimination losses. First unsuccessful revisions occur at rounds 1/2/3 in 113/7/1 cases. This is post-hoc assisted coding, not independent causal adjudication.

Extract the trace ZIP, then run:
```
python regression_analysis/analyze_regressions.py --traces regression_traces --out reproduced_regressions
```

## Fresh EVM replay  -  2026-12-08

Four fixed tests from two purposively selected trajectories were executed afresh with the same archived evaluator. All 22 variant outcomes (12 primary) exactly matched the original evaluation records, including oracle values, steps, EVM timestamps and bytecode identities. No model inference was performed. This does not constitute cross-engine validation or a replay of all 121 regressions.

The article includes the method, results and Appendix F (Table F3). `replay_package.zip` retains the full selected replay archive, contract sources, compiler and CPU dependencies, fresh outputs, logs and expected outcomes, with identifying paths redacted. See its `PUBLICATION_README.txt`, `PUBLICATION_MANIFEST.csv` and `PUBLISHED_SHA256.json`. The separate `replay_verification/` folder contains the independent comparison and audit. The convenience portable launcher is syntax checked but was not used for the recorded execution. Python 3.12 and Linux x86_64 are external prerequisites.

## Expert review - 2026-12-10

Two experts reviewed all 68 requirements and their three variants (204 judgments each). They agreed on every paired decision: 136 satisfies and 68 violates per expert, with Cohen kappa = 1.00. Source-decoded judgments also matched the author key in all 204 positions for each expert. No requirements were excluded. Independence, lack of access to the other expert's decisions and author key, and relevant DeFi/token-development and security-audit experience were confirmed by the authors. These statements do not constitute direct observation of the annotation sessions.

The 31-page article adds the method in Section 3.3, results in Section 4.1, and Appendix G with the agreement matrix. This retrospective review supports requirement-specific contrasts under the supplied contexts; it does not establish whole-program equivalence, critic accuracy, or correctness of generated tests.

- [Current article PDF](https://anonymous.4open.science/r/test-generation-repair-BD4E/manuscript/main.pdf)
- [Expert A: 68-requirement table](https://anonymous.4open.science/r/test-generation-repair-BD4E/expert_review/Expert_A_68_Requirements.csv)
- [Expert B: 68-requirement table](https://anonymous.4open.science/r/test-generation-repair-BD4E/expert_review/Expert_B_68_Requirements.csv)
- [De-identified expert-review package](https://anonymous.4open.science/r/test-generation-repair-BD4E/expert_review_package.zip)

The package retains all decisions, rationales, confidence ratings, source mappings, original-hash reconstruction checks and the returned text chunks. Names and identity/signature fields from the original workbooks are excluded. Boundary whitespace trimming in spreadsheet cells is documented, not treated as byte identity with the original sources. All 204 source-bundle hashes and 68 context hashes were reconstructed successfully. Verify the exported evidence without additional packages:

```sh
python expert_review/verify_export.py
```

The original Springer class and bibliography style are retained. The separately named local style derivative omits unavailable publisher locations instead of displaying placeholder question marks; bibliographic facts and DOI links are unchanged.
