# When Language Models Revise Smart-Contract Tests: Recovery, Regressions, and Cost

Recorded analysis data and manuscript for an exploratory comparison of bounded JSON/EVM test-generation procedures for Solidity contracts.

## Scope

This is an **analysis-reproduction package**, not a self-contained model/EVM rerun. It contains 6,120 natural-generation rows, 3,024 recovery pairs, and 549 representation-transfer rows. Transfer has no execution endpoint. Independent human semantic adjudication is incomplete. Success refers to authored executable contrasts, not full semantic correctness.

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

The original contract workspace, model weights, runtime dependencies and raw physical receipts are not included. Complete experimental reruns require these additional artifacts. The public study configuration omits a non-scientific conversational execution-authorization field; experimental settings are retained.

## Interpretation

Ancestry-cluster means give equal weight to 18 clusters. Repeated requirements and seeds are not independent contracts. Paired comparisons use a nine-test Holm family. Clean-start preservation depends on stopping and selection rules. Attributed procedure costs must not be summed as unique physical costs.

## Anonymized review copy

This snapshot contains no Git history. Project labels, account links and the notebook filename have been anonymized. Scientific data tables are unchanged. Author-defined artifact identifiers are retained for analysis joins. Original rights notices for third-party template files are retained.

## Licence

Original project code and authored repository material are released under the [MIT License](LICENSE). Third-party Springer template files retain their original licence; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Model weights and upstream contracts are not distributed or relicensed here.

Anonymous review repository: https://anonymous.4open.science/r/test-generation-repair-BD4E/
