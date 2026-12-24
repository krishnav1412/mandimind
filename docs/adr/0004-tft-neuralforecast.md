# 0004. Temporal Fusion Transformer via NeuralForecast

- Status: accepted (implementation in Milestone 3)
- Date: 2026-12-22

## Context

The paper's headline result is an ablation in which every model is compared on **identical**
rolling-origin splits (BUILD_PROMPT §0.4, §4). Baselines come from `statsforecast`.

## Decision

We use Nixtla **NeuralForecast**'s `TFT` for the Temporal Fusion Transformer.
- It shares the `unique_id / ds / y` data format and the `cross_validation(n_windows, step_size,
  h)` API with `statsforecast` and `mlforecast`. Baselines, LightGBM and TFT can therefore be
  scored on exactly the same cutoffs by the same harness in `mandimind.eval`.
- Covariates map directly onto the spec: `stat_exog_list` (market, commodity), `futr_exog_list`
  (calendar, season, known policy dates) and `hist_exog_list` (arrivals, weather, NDVI).
- Quantile output uses `MQLoss(level=[80])` or explicit quantiles, which gives P10/P50/P90.

## Alternatives considered

- **PyTorch Forecasting.** This is the reference TFT implementation, with richer built-in
  attention plots. However, its `TimeSeriesDataSet` and Lightning trainer form a second data
  pipeline and a second split mechanism, and that is exactly where leakage and mismatched
  windows creep in.

## Consequences

- Interpretability: NeuralForecast exposes TFT's variable-selection weights. If it turns out to
  lack per-forecast attention plots, we extract them from the underlying module and document how
  in `docs/modules/models.md`.
- If the experiments show a real gap, we revisit this ADR rather than run both libraries.
