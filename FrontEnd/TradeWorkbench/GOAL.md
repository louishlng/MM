# MM — Strategic Product Goal

**Approved direction:** 14 December 2026  
**Baseline:** `pricer-v1.4.0` (current MM/ORE workbench, including custom equity FCN)  
**Target:** MM v2.0.0 — integrated institutional derivatives trading and independent risk management platform.

## Mission

Evolve MM from a standalone multi-asset derivatives pricer into a decision-support platform for front office, independent market risk, counterparty credit risk, treasury, finance and risk committees. Risk must be actionable, explainable, reproducible, controlled and auditable.

The platform must support drill-down from legal entity to desk, portfolio, trade and risk factor, with consistent units, valuation dates, currencies and model/market provenance. Preserve the actual ORE engine and segregate any independently implemented custom model with explicit engine identity, assumptions, limitations and validation evidence.

## Release roadmap

| Release | Theme | Deliverables |
|---|---|---|
| v1.5.0 | Risk Control Center | Executive risk dashboard, enhanced risk cube, limit management, breach workflow, pre-trade incremental risk and versioned market/valuation snapshots |
| v1.6.0 | P&L and Market Data | Daily/MTD/YTD P&L with attribution and reconciliation, historical/intraday snapshots, data quality, independent price verification (IPV), curve and surface monitoring |
| v1.7.0 | Structured Product Risk | FCN/autocallable lifecycle, fixing and settlement events, exotic Greeks, barrier proximity, cashflow/physical delivery exposure, correlation and concentration analysis |
| v1.8.0 | Enterprise Stress Testing | Scenario library, trade/portfolio full revaluation, historical/hypothetical/reverse scenarios, risk contribution, stress limit impacts |
| v1.9.0 | Counterparty & Collateral | Counterparty hierarchies, netting sets, CSA terms, exposure/PFE, collateral and funding stress, wrong-way risk, margin calls and counterparty limits |
| v2.0.0 | Institutional Risk Platform | Regulatory capital analytics (FRTB, SA-CCR, CVA), model governance, audit, batch scheduling, reporting and grounded AI risk assistant |

## Immediate priority: v1.5.0 Risk Control Center

1. **Executive dashboard:** NPV and coverage; daily P&L when prior consistent snapshots exist; VaR/ES; stress losses; exposures and margin; current limits, outstanding exceptions and concentration drill-down. Distinguish missing from zero, stale from current, actual engine result from illustrative data.
2. **Limit management:** configurable scope/measure/currency, gross/net basis, warning and hard thresholds, threshold utilization, breach creation and escalation, acknowledgment/approval, remediation and audit history. Include notional, sensitivities, VaR/ES, stress, PFE, concentration, funding and stop-loss measures as they become reliably available.
3. **Pre-trade simulation:** preview candidate deal and calculate baseline, after-trade and incremental risk on the same coherent market snapshot, then show applicable limits and warnings before any booking. Hypothetical trades must remain separate from the actual book; no automatic booking/approval.
4. **Snapshots:** persist immutable as-of market data, inputs, trade/book revision, configuration, model/engine version, currency, results and exceptions. Support repeatable runs and comparison without overwriting history.
5. **Portfolio risk cube:** group and pivot by entity, desk, portfolio, asset class, product, currency, underlying, tenor, curve, counterparty, netting set and risk measure. Include coverage and units. Extend custom FCN valuation to controlled bump-and-revalue sensitivities with common random numbers and simulation error; do not mix incompatible as-of dates or models silently.

## Target functional modules

- **Risk Command Center:** executive, desk and portfolio dashboards; risk alerts; concentration; exceptions.
- **Trading:** blotter, valuation, amendments, lifecycle, portfolio hierarchy, pre-trade simulation.
- **Market Data:** market-convention explorer, historical snapshots, curve/surface calibration and data quality/IPV.
- **Portfolio Risk:** Greeks, key-rate DV01, CS01, volatility grids, cross-gamma, vanna/volga, dividend, correlation and funding sensitivities, contribution analysis.
- **P&L:** delta/gamma/vega/theta/rates/carry/roll-down/credit/correlation/lifecycle/new-trade attribution, residual and full revaluation reconciliation.
- **Structured Product Risk:** FCN/autocallable, observation date calendar, barriers, probability of redemption/delivery, expected cashflows and delivery, underlying concentration, spot-volatility and spot-correlation stress.
- **Market Risk & Stress:** VaR, ES, backtesting, historical/hypothetical/combined and reverse stress; scenario library; portfolio/trade drill-down.
- **Counterparty & XVA:** EE, EPE, ENE, PFE; contractual netting/collateral; credit and funding inputs; CVA/DVA/FVA/MVA where model supports; wrong-way risk and exposure limits.
- **Liquidity & Margin:** projected cashflow/funding gaps, collateral balances, haircuts, variation and initial margin under supported methodologies.
- **Risk Control:** pre/post-trade limits, limit utilization, breaches, escalation and approvals.
- **Regulatory Capital:** FRTB SA/IMA analytics, SA-CCR and CVA capital; jurisdiction-specific configuration and validation required.
- **Administration:** versioned models, portfolio hierarchy, batch/run monitoring, permissions and audit trail.
- **AI Risk Assistant:** answer risk questions using authorized data and deterministic MM analytics; cite run IDs/evidence; no invented metrics, automatic trading or independent approvals.

## Target navigation and UI

Retain the compact MM light/dark theme, inline labels, single-row filters on desktop, financial number formatting, responsive tables, market-convention displays and tabbed deal reports. Preserve existing working pages while progressively introducing grouped menus:

1. Risk Command Center
2. Trading (Trade Blotter, Trade Valuation, Pre-Trade Simulation, Lifecycle)
3. Market Data (Explorer, History, Calibration, Data Quality/IPV)
4. Risk Analytics (Portfolio, P&L, Structured Products, VaR/ES, Stress, CCR, XVA, Liquidity/Margin)
5. Risk Control (Limits, Breaches, Alerts)
6. Regulatory Capital (FRTB, SA-CCR, CVA)
7. Administration (Models, Portfolios, Batch, Audit)

## Usability — mandatory development principle

- Design for traders and independent risk managers, not engine specialists: sensible defaults, guided tasks, contextual definitions, readable financial units, discoverable exceptions and progressive disclosure of advanced inputs.
- Minimize clicks and unnecessary scrolling; compact one-row filters, keyboard-accessible controls, clear focus, responsive layouts, accessible contrast in both themes.
- Every dashboard number must expose scope, currency, date, coverage and source, with drill-down and a clear action. Never hide missing or stale data.
- Provide safe pre-trade previews, explicit confirmations for state changes, recoverable errors, status/progress, CSV/JSON export and actionable help. Validate representative end-to-end user journeys before release.

## Engineering and release acceptance criteria

- Preserve previous version branches/tags; deliver each release independently and avoid destructive changes to local books.
- Preserve genuine ORE report output; label custom models, assumptions and supported product scope.
- Use dated, coherent market snapshots and normalized financial units. No synthetic market quotes presented as live; no invented risk results for unsupported products.
- Include sample trades, sample market data, reproducible sample reports, documented inputs/conventions and regression verification for each feature.
- Calculate with validated inputs and explicit currency conversion; do not aggregate inconsistent units, as-of dates, netting sets or probabilities.
- Provide trade-level drill-down, coverage and exceptions, CSV/JSON exports and immutable run provenance.
- Validate pricing, lifecycle, risk aggregation, boundary cases, UI and API; use independent benchmark or model validation before claiming production suitability.
- Implement control ownership, approval and audit rather than automatically overriding limit breaches or accepting trades.
- Treat regulatory capital calculations as analytical until independently validated against applicable rules and jurisdiction.
- Maintain a release log including known limitations, open issues and next priorities.

## Success definition

By v2.0.0, MM can support a traceable workflow from pre-trade valuation and incremental risk through booking, lifecycle, market data, portfolio risk, limits, P&L, stress, counterparty/collateral, XVA and capital analysis, with decision-ready dashboards and evidence-driven AI explanations. Production readiness requires independent model validation, data controls, security, performance, operational and regulatory acceptance; it is not implied by implementing the software.

**Original next milestone: v1.5.0 — Risk Control Center (see release checkpoint below).**


## Release checkpoint (14 December 2026)

- v1.5.0 implementation: separate preserved release branch, local risk-control
  storage, scenario/Greeks repricing, snapshots, cube, limits, breach audit,
  pre-trade preview and FCN risk factors.
- v1.6.0 implementation: separate cumulative release branch with market
  governance, independent quote/mark verification, snapshot P&L bridge,
  full repricing attribution, market override review, native diagnostics,
  market-only FCN inputs and historical report persistence.
- Independent validation and full runtime testing remain required; historical
  ORE date ingestion and official accounting P&L are not complete.
- Next planned milestone: v1.7.0 Structured Product Risk Management.

### v1.7 checkpoint
Structured risk dashboard, booked FCN lifecycle/evidence/confirmation, model
probability and delivery reports, per-factor sensitivities, spot-vol stress grid
and underlying concentration. Actual cashflows/market closes must be supplied;
no settlement execution or broader structured lifecycle support claimed.

### v1.8 checkpoint
Saved scenario library, source-labelled hypothetical and user historical shock
vectors, asynchronous replay-based enterprise stress, cancellation,
portfolio/scenario heatmap, trade contribution, loss budgets, discrete reverse
stress and matching-run comparison. No unsupported historical calibration,
PFE/margin revaluation or global reverse-stress optimization claimed.

### v1.9 checkpoint
Versioned counterparty hierarchy/legal-netting/CSA assumptions, dated collateral,
current exposure/VM, path-import EE/ENE/PFE and independent CVA proxy, joint
group aggregation on aligned complete paths, stressed haircut/mark/hazard
sensitivity, current/PFE credit limits and indicative liquidity forecast.
Preserve matching native ORE reports; no claims of regulatory or legal approval.
Searchable navigation, remembered sidebar, captured-snapshot shortcuts, clear
scope and coverage, input templates and saved report workflows improve usability.

**Next planned milestone: v2.0.0 — Institutional Risk Platform**, with prior
release branches preserved. Independent engine/model validation and full
Windows/browser integration testing remain prerequisites.

### v2.0 checkpoint (institutional workbench milestone)

Institutional workspace and centralized snapshot reporting, bounded regulatory
calculation kernels, independent mark tests and reviewer dispositions, queued
same-input replay batches, deterministic evidence assistant, opt-in local
role/CSRF controls, navigation context, accessible report sorting. Public
workflow benchmark and rendered HTML/HTTP fixture audit recorded in
USABILITY_REVIEW.md. Not a certified bank deployment: actual ORE/browser UAT,
full regulatory factor mapping and validation, jurisdiction-specific capital,
enterprise security, production orchestration, accounting feeds and LLM
integration remain outstanding.
