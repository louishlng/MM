# MM v1.4.0 - advanced risk and margin workbench

v1.4.0 builds on the preserved v1.3.0 portfolio analytics branch. The new **Advanced Risk** page at /advanced-risk includes:

| Capability | Booked MM portfolio | Original ORE examples |
|---|---|---|
| VaR / expected shortfall | Factor delta-normal using matching actual ORE quote sensitivities and explicit independent daily volatility assumptions | Native parametric and historical simulation VaR |
| Exposure / PFE | Native ORE uncollateralised EUR swaps/FRAs and EUR/USD FX forwards/options, EUR reporting currency | Native FX exposure, PFE and CVA |
| XVA | Native CVA and DVA for the supported booked IR/FX scope | Native CVA, DVA, FBA, FCA, MVA using supplied model, credit and funding data |
| Initial margin | Native IM schedule from repriced USD NPVs, reported notionals and maturities for rates, FX and equity | Native SIMM 2.6, IM schedule, dynamic IM; compatible optional CRIF CSV upload |

The booked simulation uses a constant one-factor LGM for each currency, a constant FX volatility, uncollateralised netting sets, a quarterly 25-year grid, and explicit constant counterparty/own hazard and recovery assumptions. These defaults are demonstration model inputs, not calibrated market or regulatory estimates. User can choose simulation paths and PFE confidence. Booked FVA/MVA, structured and equity exposure simulation, and current-production SIMM calibration remain pending. The original ORE examples are separate dated portfolios and never substituted for booked trade values.

Booked schedule margin reprices selected trades in USD, groups by booked counterparty/netting set, and requires a classified product class. It is a selected portfolio slice, not a certification of legal netting, cross-portfolio collateral, or regulatory margin. Structured product classification requires compatible user-supplied CRIF. The book factor VaR is delta-normal, zero-correlation and square-root-of-time; default volatilities are editable assumptions, not historical estimates. The native VaR examples preserve their original covariance/scenario inputs.

Native runs execute in isolated temporary input/output directories under the existing engine lock, with asynchronous status polling. Native reports show date, scope, units, and original source. The advanced report explorer provides EPE/ENE/PFE line charts, XVA components, VaR and margin report tables, DIM evolution and CSV export. Missing/uncomputed XVA components are blank rather than fabricated. Report rows containing both totals and components are not added together. Simulation path counts and input shocks are visible; low path counts are illustrative, not production-converged.

Local verification: all native example analytics completed; the seeded IR and FX books produced native exposure/PFE/CVA/DVA, and schedule margin was computed for the seeded rates, FX and equity portfolios. The booked factor VaR used the verified v1.3 sensitivity report. Native case archives are included where available; detailed booked output remains local.

API:
- GET /api/advanced-risk/cases
- GET /api/advanced-risk/results
- POST /api/advanced-risk/run
- GET /api/advanced-risk/job/<id>
- POST /api/advanced-risk/book-var

## What's new in v1.3.0

- Portfolio Risk is a working three-view workspace at /portfolio-risk: Book Explorer, Risk Ladders and Scenario Analysis.
- Book Explorer supports group by portfolio, asset class, trade type, NPV currency, counterparty and netting set, bar charts, expandable groups and deal-level metrics.
- Rates ladder supports up to four selected quote currencies across 0-1Y, 1-3Y, 3-5Y, 5-10Y and 10Y+ tenor buckets. Vega grid shows trade asset class by expiry, with distinct lognormal and normal quote conventions.
- Scenario analysis has preset/custom equity, rate, CDS spread and USD FX shocks, before/after NPV, isolated factor P&L, combined P&L, non-additivity residual, allocation chart and drill-down.
- Risk jobs run in the background with progress polling; actual results are stored locally and invalidated when portfolio revisions or market override inputs differ. The untouched sample trade book automatically displays archived verified reference results, labeled as such.

### Quote-bump methodology

All calculations use separate ORE NPV repricings of the same booked trade definitions with the 10 February 2025 historical market and fixed valuation date. Base and shocked values are in the same reporting currency. The market is rebuilt after each shock. The measures are explicit input-quote sensitivities, not calibrated-curve analytic Greeks.

| Measure | Shock or calculation |
|---|---|
| Equity delta | Half the NPV difference between +1% and -1% equity spot/forward price quotes |
| Equity gamma | Up NPV plus down NPV less twice baseline, for the same 1% shocks |
| DV01 | +1bp direct IR rate quotes (not futures prices or basis ratios) |
| CS01 | +1bp CDS credit spread quotes |
| FX sensitivity | +1% USD strength on USD-linked FX spot and forward-point quotes, not a currency exposure notional |
| Lognormal vega | +1 absolute volatility point on explicit RATE_LNVOL quotes |
| Normal vega | +1bp absolute normal volatility on explicit RATE_NVOL quotes |
| Theta | Unavailable; a consistent historical time roll and fixings are required |
| Scenario P&L | Combined shocked NPV minus base NPV |
| Interaction | Combined P&L less the sum of the four isolated P&Ls |

Price-sourced option surfaces are not directly bumped as volatility quotes. Sensitivities reflect the defined market quote transformations and model calibration response. Bucket totals sum the available bucket changes; these are not guaranteed equal to a parallel shift. Scope, valuation currency, book revision and market override inputs must match for displayed results. Missing quotes, failed repricing steps and invalid NPVs are reported, not approximated.

### Verified example

The seven-deal sample book was revalued for all seven sensitivity shocks, the USD five-bucket rates ladder, the lognormal vega grid, and a scenario with equities -5%, rates +25bp, CDS spreads +25bp and USD strength +2%. All tested shock steps returned actual ORE valuations.

| Scenario metric | USD |
|---|---:|
| Base NPV | 5,785,207.48 |
| Scenario NPV | 5,092,770.27 |
| Combined scenario P&L | -692,437.22 |
| Equity isolated P&L | -469,737.77 |
| Rates isolated P&L | -187,401.18 |
| Credit isolated P&L | 0.00 |
| FX isolated P&L | -39,499.82 |
| Interaction | 4,201.55 |

Actual reports are in `sample_reports/portfolio_risk_overview.json`, `portfolio_risk_rates.json`, `portfolio_risk_vega.json` and `portfolio_risk_scenario.json`. An asynchronous scoped risk job, persistence, no-shock P&L and archived-sample invalidation were also verified. v1.4.0 adds the advanced analytics described above. Time-roll theta, client risk profiles and credit facilities remain unimplemented.

### Portfolio Risk API

- GET /api/portfolio-risk/config: supported rate currencies and tenor buckets
- GET /api/portfolio-risk/results: stored or verified sample results
- POST /api/portfolio-risk/run: start overview, rates, vega or scenario job
- GET /api/portfolio-risk/job/<id>: live job status and results

## What's new in v1.2.0

- Shared MM icon, dark theme and sidebar across separate pages.
- Trade Valuation: /, retaining the sample catalogue and valuation reports.
- Market Data Explorer: /market-data, with asset-class subpages (rates, fx, equity, bonds, credit, commodity, inflation, cross and fixings), quote coverage charts, selectable market series and paginated quote tables.
- Market quotes retain native units. Rates and volatility values are not mixed with prices in a single series. Historical fixings are read-only. Quote overrides are shared with the pricer through browser-tab session storage. Market data CSV export includes all filtered observations, not just the visible page.
- Portfolio Risk: /portfolio-risk, a separate planned analytics workspace. No risk values are synthesized.

## Run

From the repository root with Python 3.14 and the ORE Python package installed:

```powershell
.\.venv314\Scripts\python.exe .\FrontEnd\TradeWorkbench\workbench_server.py
```

Open http://127.0.0.1:8765/. The catalogue and historical market snapshot load automatically. Navigate to Market Data for the full explorer and Portfolio Risk for the separate risk workspace. Choose an asset class and instrument, edit the trade fields if needed, select reporting currency, and run the valuation. Use the Market Data family selector, search box and pagination to find quotes; edits affect the next run only. Quote values are displayed in native ORE units (rates are decimals unless the quote specifies another convention).

## Sample coverage

| Asset class | Sample trade variants |
|---|---:|
| Interest rates (including cross-currency rates) | 53 |
| Foreign exchange | 17 |
| Equity | 15 |
| Structured products, scripted and hybrid | 33 |
| Total | 118 |

The 10 February 2025 historical Products example has 52,323 input market quotes and 3,496 fixing rows. The copied configuration includes pricing engines, conventions, today's market, curves, reference data and script library. The sample trade editor preserves XML structure and attributes; values are editable but the trade type and the historical pricing date are fixed to the selected sample. The original sample XML and matching model configuration entries are available on screen.

## Reference report runs

The following four representative defaults were successfully executed locally using ORE 1.8.18.0, with USD reporting currency and unchanged sample market inputs on 10 February 2025.

| Sample | USD NPV | Cashflow rows |
|---|---:|---:|
| IR vanilla swap | -243,954.87 | 56 |
| FX forward | 75,278.05 | 2 |
| Equity European option | 2,528,489.11 | 1 |
| Scripted Asian basket option | 6,010.74 | 0 |

The `sample_reports/` directory contains actual deal-level report excerpts, with counts of all reports returned by those runs. The live report selector exposes the full returned reports and CSV/JSON export.

All 118 sample variants are available for examination and valuation attempts. Only the four examples above have been executed as part of this integration verification. Some exotic samples may require different ORE engine versions or configuration; failed runs report the actual engine error. v1.3.0 adds explicit quote-bump revaluation and scenario analytics as documented above; advanced simulation-based risk is covered by the v1.4.0 workspace for the supported scopes.

## API

- GET /api/instruments: instrument catalogue
- GET /api/instruments/<sample-id>: original trade and editable leaf fields
- GET /api/product-market: historical snapshot and quote family counts
- POST /api/price-product: selected sample, field edits, market quote overrides and reporting currency
- GET /api/product-fixings: historical fixing observations
- GET /api/health: binding availability

The original single-swap API remains available for existing clients. The sample pricer uses the Products example configuration independently of the original API example.

## Trade Blotter and portfolio valuation (v1.2.0)

The Trade Blotter page is available at /trade-blotter. The local SQLite book is initialized with seven historical example deals across IR_1, FX_1, EQ_1 and STRUCT_1. It persists across server restarts in the ignored `.mm_data/` directory. On Trade Valuation, the Portfolio field defaults to the asset class's sample portfolio. Choose or enter an assignment and click Save to Trade Blotter. Trade IDs must be unique. Portfolio assignments can also be changed from the blotter.

Use the valuation toolbar to run all portfolios or one selected portfolio in a common reporting currency. The engine receives a single combined portfolio XML, with portfolio_id stored in each trade envelope's AdditionalFields. Results are joined to the stored book by trade ID. The latest run is stored locally; booking or reassigning invalidates that run, and a scoped run does not mix values from earlier runs.

The pivot table supports Portfolio, NPV currency, asset class, trade type, counterparty, netting set and contract currencies as dimensions. Measures include reporting-currency net, gross, positive and negative NPV, same-currency local NPV, booked and valued trade counts, cashflow rows and risk-factor reference counts. Local NPV is never summed across differing NPV currencies. Click a cell to drill down, and export the pivot or trade details as CSV. Risk-factor references are counts, not computed sensitivities.

Verified historical sample run (10 February 2025, USD reporting currency, unchanged quotes):

| Portfolio | NPV currency | Trades | Reporting NPV (USD) |
|---|---|---:|---:|
| EQ_1 | USD | 2 | 5,056,939.49 |
| FX_1 | USD | 2 | 192,585.11 |
| IR_1 | EUR | 2 | 529,672.15 |
| STRUCT_1 | USD | 1 | 6,010.74 |
| Total | Mixed | 7 | 5,785,207.48 |

The actual sample result is saved in `sample_reports/portfolio_blotter.json`. All seven trades returned matching reporting-currency NPVs; the run returned 62 cashflow rows and 35 trade-wise risk-factor reference rows. Booking, duplicate ID rejection, portfolio assignment, stale-run invalidation and a separate scoped FX valuation were also checked. Portfolio Risk in v1.3.0 adds the quote-bump sensitivities and scenarios documented above; the v1.4.0 workspace adds VaR, XVA and margin with the supported scopes described above.

### Trade Blotter API

- GET /api/blotter: book, portfolio names and latest valid run summary
- POST /api/blotter/trades: book a sample trade and assign a portfolio
- PATCH /api/blotter/assignment: change a trade's portfolio
- POST /api/blotter/value: run the complete book or one portfolio

## Custom equity - Autocallable - FCN

Select Equity > Custom - Autocallable - FCN in Trade Valuation. The indicative
HKD three-stock template uses 10 notes of HKD 10,000, a 0.64% fixed coupon per
period, 100% daily autocall from 22 June through 19 November 2026 (scheduled
Hong Kong trading days), 78% exercise strike, no knock-in, and physical maturity
settlement below the strike. The six editable periods and payment dates reflect
the indicative terms. All initial closes, spot prices, flat rate, volatilities,
dividend yields, correlations, FX and expense assumptions are illustrative.
Replace them with independently verified inputs. No live market data is supplied.

Model: MM correlated lognormal Monte Carlo under HKD risk-neutral dynamics,
ORE Hong Kong calendar, ACT/365 time steps, continuously compounded flat HKD rate
and optional flat issuer discount spread. Uses exact daily close observations and
scheduled trading-day coupon proration; early cash settles after the entered
business-day lag (default 3). Cash redemption is par less entered expenses;
physical settlement includes whole shares plus rounded fractional cash and
entered expenses. Physical share delivery is valued at conditional expected
settlement-day price. The NPV is gross signed note value; subscription PV and
net trade PV are separately reported if issue payment is still outstanding.
Historical closes (JSON mapping ISO dates to three prices in ticker order)
must cover elapsed call dates up to termination; disrupted dates (JSON list)
can be excluded. Expiry disruption requires amending dates. No corporate-action,
issuer default/recovery, stochastic rates, calibrated smile or liquidity model;
calendar and inputs require verification before production use.

Run outputs: deal NPV, expected future cashflows, six-period schedule, daily
call schedule, model inputs and underlying data, autocall/physical delivery
probabilities and Monte Carlo standard error. Cashflows are probability-weighted
not contractual guarantees. Reproducible sample in
`sample_reports/Custom_Autocallable_FCN.json`.

Use EQ_FCN_1 and HKD or USD (entered HKD per USD) for FCN portfolio valuation.
Custom FCNs have a different as-of date and separate market inputs from the ORE
2025 Products snapshot; mixed ORE/FCN valuation is deliberately rejected.
Native ORE risk bumps, VaR, PFE, XVA and margin are not yet routed for this model.
The ORE Products sample routes and original trade book remain unchanged.


## MM v1.5.0 — Risk Control Center

Open **Risk Control Center**. Choose a portfolio/reporting currency, label and
capture an immutable valuation. Optional stress and full-risk selections perform
actual repricing; full risk can be slow. Select a prior snapshot, group the cube,
drill through a group, export the complete input/market/provenance JSON or cube CSV.
Quotes are from the ORE sample dated 2025-02-10 (not live); custom FCN has its own
explicit dated market input. The local control database is
`.mm_data/risk_control.sqlite3` and never replaces the original blotter.

Create a limit with scope, currency, measure, amount and warning threshold.
Capture evaluates applicable limits and persists breaches. Acknowledge with
reviewer/action; resolution requires later valid measurement below threshold.
Unmeasured/stale metrics are not zero. Local reviewer labels are not authentication.
Disable limits to preserve their audit history. Whole-book limits require a
whole-book snapshot; a scoped preview does not validate other scopes. PFE and
margin native reports are preserved only when an advanced run exactly matches
scope/revision/date/currency/market signature; no unsafe aggregation of PFE.

Pre-trade: on Trade Valuation enter a unique hypothetical ID and portfolio and
choose **Preview portfolio risk**. Before/after marks, stress and optional Greeks
and assumed delta-normal VaR/ES are computed on coherent inputs and limits are
checked without saving a booking or breach. VaR/ES assumptions are displayed;
pre-trade PFE/IM and regulatory capital are not implemented here.

Custom FCN sensitivity uses per-path reproducible random streams (changed from
v1.4), +/−1% underlying spot, +1 vol point, +1bp rate/dividend/issuer spread,
and +0.01 pair correlation if PSD. Model risk and barrier discontinuity remain;
base valuation may differ from the archived v1.4 FCN sample due to the stream
change. No aggregate VaR/ES claimed for FCN. Separate engine, dates and market
inputs remain mandatory.

Core checks: `python -m unittest test_control_core -v`. Reference report
`sample_reports/risk_control_reference.json` derives from archived actual
ORE blotter values; missing risk results remain null. End-to-end ORE repricing
requires the installed Windows ORE runtime and repository example inputs.

## MM v1.6.0 — P&L and Market Data Governance

Open **Market Governance** and **P&L Management**. Both retain light/dark mode,
compact filter rows, drill-down, and report export.

- Capture current effective source quotes (including explicitly identified
  browser scenario overrides) without changing the sample file. Every snapshot
  stores quote rows, source date, source digest and creation time; repeated
  content is deduplicated. Compare snapshots by quote in financial display units.
  Same-date snapshots are not historical returns. Quality checks flag invalid
  values, duplicates and dates versus the selected reference. No automatic repair.
- IPV uses exact date/identifier and user-supplied independent quote CSV
  (`date,quote,independentValue,bid,ask`; bid/ask optional together). The threshold
  is absolute in the native quote unit; use comparable quote families. The
  report records missing/ambiguous quotes and exceptions. Actual independent
  vendor data is not included.
- Propose a source-row override with proposer and reason, review with a different
  reviewer label, then explicitly apply the approved quote to browser session
  overrides. The audit register is local, not an authenticated four-eyes
  production workflow; existing quick quote edits remain hypothetical scenarios.
- Calibration replay runs native ORE full analytics against the saved inputs
  when engine/configuration/source hashes match. Inspect and export reported
  calibration, curve and market reports. Availability is not independent validation.
- P&L Management bridges two comparable immutable valuation snapshots. It
  classifies unchanged, amended, new and removed trades, presents mark change
  and coverage, and optionally accepts a complete signed user-supplied cash
  movement ledger (`tradeId,amount`). This is not an accounting ledger
  reconciliation. Prior-date/MTD/YTD panels display available dated mark changes
  only; if no recent earlier boundary snapshot exists, show unavailable.
  The ORE Products sample has one fixed source valuation date; same-date
  comparisons are scenario/revaluation effects, not historical daily P&L.
- Full revaluation attribution replays unchanged trades sequentially by market
  quote family, explicitly reports replay residuals, and keeps inventory effects
  separate. FCN replays time/fixings, spot, vol, dividend, rate, spread, FX and
  correlation inputs. Attribution is order-dependent, not a sensitivity-based
  Taylor expansion. Missing runtime/configuration or incomplete coverage does not
  fabricate factor P&L. Compare results with independent valuation CSV
  (`tradeId,date,currency,npv`) using exact date and currency.
- Optional FCN inputs in Risk Control Center capture allow market-only snapshot
  changes by trade ID, without altering booked economics. Specify actual
  supplied closes for elapsed observations (and dates), model fields or per
  ticker spot/vol/dividends. For example:
  `{"MM-EQ-FCN-001":{"MarketAndModel":{"ValuationDate":"2026-05-13"},"Underlyings":{"0005.HK":{"Spot":101}}}}`.
  FCN and ORE dates/engines remain separate.
- Select **Record limit breaches** when a snapshot is intended for monitoring;
  uncheck for exploratory scenarios. Acknowledgment is not resolution.
  No actual trade or previous snapshot is altered.

Reference data/reports: `sample_reports/governance_market_reference.json`
(actual historical source excerpt with labelled illustrative +1bp override/IPV
inputs); `sample_reports/ipv_example.csv` (illustrative independent inputs);
`sample_reports/pnl_reference.json` (identical archived ORE marks used as a
zero-change control fixture, not two engine runs). Do not treat these as current
prices or production results. 11 dependency-free unit checks:
`python -m unittest test_control_core test_governance_core -v`.
Full new ORE/FCN end-to-end execution and UI verification require the actual
local MM installation; independent model and policy validation remain essential.

### Known scope gaps
Historical ORE time-series ingestion / arbitrary-date valuation, authenticated
enterprise maker-checker, real accounting cashflows, sensitivity-based P&L
attribution, comprehensive pre-trade PFE/IM, and production operational controls
are not yet complete. The current release provides supported snapshot-based
analytics and explicit unavailable states; it does not claim bank-wide
production readiness.

## MM v1.7.0 — Structured Product Risk

Book a custom FCN and open Structured Product Risk. Review as-of date, barrier
distance, observation calendar and missing fixing status. Record three actual
closing prices with a source/operator, or a valid non-expiry disruption; prior
missing closes block determination. Fixing corrections append evidence.
Cash/physical obligations are determined from actual supplied closes; confirm
only due payment/share delivery separately, with reference. No accounting
posting, security transfer or automatic trade amendment. The register does not
change original booking; for other valuation pages use snapshot-specific input.

Price the selected FCN with dated spots and confirmed fixings, using its booked
vol/dividend/rate/correlation assumptions. Optional actual per-factor Greeks,
combined stress, common-random-number 3×3 parallel spot/volatility stress grid,
redemption distribution, expected cashflows, expected days to redemption, and
expected signed shares. Forecasts are not confirmed cashflows; post-expiry use
lifecycle only. Aggregate gross linked nominal by ticker is concentration only,
not additive across basket constituents. Model support remains three HKD stocks,
daily worst-of autocall, no knock-in, fixed coupon and physical settlement.

Four deterministic lifecycle tests verify missing-close, early call/coupon,
physical share quantities and exact confirmation matching; these are synthetic
contract fixtures, not actual market observations. Archived FCN sample report
remains a v1.4 valuation; new pricing requires user ORE calendar/bindings.

## MM v1.8.0 — Enterprise Stress Testing

Open Enterprise Stress Testing, select a saved valuation snapshot and compatible
scenario vectors. The initial presets are explicitly hypothetical. User-supplied
historical shocks require a date/source; no actual historical return dataset
is shipped. Full repricing replays exactly the captured trade XML and source
market inputs/configuration; a changed fingerprint requires a new capture or
restoring the original runtime. Baseline replay differences remain visible.
Unsupported or invalid shocks report unavailable rather than a fabricated zero.
ORE shifts eligible native rate, equity, FX, credit, volatility, commodity and
correlation quotes; FCN shifts its own inputs including dividend and issuer
spread (credit/issuer are equivalent for FCNs; no double shock). Invalid
correlation PSD/absolute-vol quotes are not clipped.

Select several scenarios or a reverse stress severity grid and positive loss
budget. The server runs asynchronously and updates progress. Cancellation happens
between reprices and preserves completed results. Reverse analysis reports first
tested crossing plus gaps, never a mathematically global minimum. Compare
portfolio/scenario heatmaps, top contributors, scenario loss budget and matching
saved shocked portfolios (e.g. hypothetical hedge comparison). Stress P&L uses
the replayed baseline; results do not modify the blotter or official breach
state. Native PFE/margin scenario simulation and actual historical shock feed
are not implemented. Three dependency-free tests cover validation, missing
coverage and reverse grid crossing.

## MM v1.9.0 — Counterparty & Collateral Risk

Open **Counterparty & Collateral** and select one immutable valuation snapshot.
Review netting sets with exact counterparty and netting identity; missing identities
are grouped by trade rather than implicitly netted. Gross positive/negative
marks and coverage are always retained. FCN issuer-note gross marks are separate
from OTC closeout marks and cannot be put under this CSA offset model.

1. **Agreements & hierarchy:** version legal-netting and CSA attestations,
   effective date, source/reviewer, thresholds, MTA, margin frequency,
   settlement lag, MPOR and parent group. These are local entered assumptions,
   not legal advice or authenticated enforceability. No cross-set netting.
2. **Collateral & margin:** record dated balances by exact set and currency,
   either explicit zero or CSV:
   `asset,currency,direction,amount,fxToBase,haircutPct,eligible`.
   Direction RECEIVED/POSTED and eligible true/false. Report gross and effective
   collateral separately with explicit FX, haircuts and eligibility. Offset only
   under attested legal/CSA scope with matching dated balance. Missing balance
   means unavailable. Estimated VM call uses thresholds and MTA, positive
   receive / negative post, not an actual margin call or IM.
3. **Exposure paths:** use matching captured native Advanced Risk reports via
   export, or import supplied netted simulated marks with
   `setKey,asOf,date,pathId,currency,npv`. Source/date/currency validation,
   rectangular path grids, minimum tail-sample size, and exact common dates/path
   IDs for joint group aggregation. Compute empirical EE, ENE, PFE, time-weighted
   EE and peak PFE per set. Full parent-group PFE uses pathwise sums of positive
   residuals only when all group sets are covered and the operator attests aligned
   joint model paths; standalone PFE is not summed. Static collateral or
   simplified lagged VM with calendar-day margin frequency/lag/MPOR freeze.
   Illustrative flat independent-default CVA proxy and joint mark/haircut/hazard
   sensitivity are not a stochastic wrong-way-risk model, regulatory CVA or SA-CCR.
4. **Credit limits:** version current-exposure and peak-PFE thresholds by set
   or parent and reporting currency, record utilization and exceptions with
   immutable reports; no automatic booking approval. Incomplete group PFE is
   unavailable. Stressed checks are hypothetical.
5. **Liquidity:** estimate cash-equivalent VM by settlement-lag date and add
   user-supplied planned payments/receipts (`date,currency,amount,source`).
   Project balances/peak funding gap, default exclude contingent receipts.
   Missing margin coverage is shown; native or supplied IM/funding amounts must
   be entered separately, no invented calls or actual transfers.

**Usability:** searchable navigation, remembered expanded/compact sidebar,
keyboard focus, shortcut from captured risk to stress or CCR, explicit selected
snapshot and coverage, editable assumptions, CSV schemas/templates, progress,
saved report selection and exports. Vol shocks to absolute ORE vols no longer
shift FX RR/BF quote spreads in v1.9; invalid negative absolute vols are rejected.
FCN rolled-date spots must be entered explicitly.

Reference `sample_reports/ccr_reference.json` plus
`sample_reports/ccr_paths_example.csv` use synthetic demo set IDs and path marks
only to validate arithmetic and show expected report layout. They do not belong
to the actual book or constitute a calibrated simulation. The existing archived
ORE native reports remain separate. Full ORE/Flask runtime and browser
verification require the user's local installed runtime; production independent
validation, legal reviews, authentication, native collateralized joint
simulation, authenticated approvals, stochastic WWR, complete XVA and regulatory
capital are outstanding.

Regression command (26 dependency-free core tests):
`python -m unittest test_control_core test_governance_core test_lifecycle_core test_stress_core test_counterparty_core -v`.

## MM v2.0.0 — Institutional Risk Platform workbench

Open Institutional Workspace for selected-snapshot management context, coverage,
portfolio/limit drill-down and linked saved stress, P&L, CCR, capital and batch
reports. Export the evidence pack (references and summary, original reports
remain separately exportable). Investigate with the deterministic evidence
assistant: supported topics, selected snapshot/run IDs, no LLM, no external
data transmission or trading actions. Model evidence: independent mark test
and distinct reviewer disposition, immutable model configuration fingerprints;
not model approval. Batch replays 1–12 saved inputs under identical source /
configuration; queue, progress, cancellation and per-capture replay difference.
No automatic pricing of a changed book or official EOD scheduling.

### Regulatory analytics — explicit scope

- SA-CCR CRE52 netting-set **RC, multiplier, PFE and EAD** arithmetic with
  externally independently mapped regulatory V, signed haircut collateral and
  aggregate supervisory add-on. Margined case includes TH/MTA/NICA and separately
  supplied unmargined comparator inputs/cap. No product-level SA-CCR add-on
  mapping or risk-weighted asset calculation.
- FRTB MAR21 ordinary-bucket delta/vega kernel from mapped regulatory sensitivity,
  prescribed risk weight and full pair correlation inputs. Low/medium/high
  correlation aggregation. Optional independently supplied curvature by scenario,
  DRC and RRAO, with explicit completeness attestation. No special bucket
  rules, automatic sensitivities mapping, curvature/DRC/RRAO calculation or IMA.
- MAR50.14–15 reduced BA-CVA arithmetic from supplied SCVA or independently
  mapped per-netting-set regulatory EAD, effective maturity, risk weight and
  IMM status. Applies 0.65 scalar. No hedge recognition or SA-CVA calculation.
- These are analytical kernels, not jurisdiction-validated regulatory reports.
  Mapping eligibility, factor definitions, local discretion, independent
  supervisory benchmark and model approval remain outside the calculation.

Primary reference chapters: [CRE52](https://www.bis.org/committees/bcbs/basel-framework/standard/cre/52/inforce/2019-12-15/published/2020-06-05),
[MAR21](https://www.bis.org/committees/bcbs/basel-framework/standard/mar/21/inforce/2023-01-01/published/2024-07-05),
[MAR50](https://www.bis.org/committees/bcbs/basel-framework/standard/mar/50/inforce/2023-01-01/published/2020-07-08).

### Optional local access controls

Existing single-user local operation remains the default. To enable local
authenticated mode, set environment variables MM_AUTH_REQUIRED=1,
MM_SECRET_KEY (random secret ≥32 characters), and on first startup only
MM_ADMIN_PASSWORD (≥12 characters). Set secrets privately in your own shell;
do not commit or paste secrets into chat. User name for first account is
`admin`. Restart; remove bootstrap password from environment after initial
administrator creation. Manage local viewer/trader/risk/admin accounts inside
Institutional Workspace. Login uses salted PBKDF2 hashes, signed HttpOnly/SameSite
session cookies, CSRF on mutating calls, API role checks and actor validation.
Default remains loopback, and v2 rejects external bind addresses; use a separately
reviewed deployment for actual institutional access. No SSO/MFA, row-level
portfolio entitlements, enterprise security audit, distributed throttling or
production approval. Local actor labels are not authenticated if opt-in is off.

### Usability and fixes

See [USABILITY_REVIEW.md](USABILITY_REVIEW.md). Public vendor workflow comparison
against Murex, Nasdaq Calypso and MSCI; 13 rendered routes audited, labels fixed,
context passed across linked modules, sortable common report tables, preserved
CCR report identity when measurement summary previously overwrote it (recover
legacy headers from matching audit records). Fixture HTTP and 36 core unit tests;
actual browser/Windows ORE end-to-end testing pending because cloud lacks the
browser executable and Flask/ORE dependencies. Tests are supplied for local use.

### AS OF and calculation indicator

Use **AS OF** in the screen header to choose the market context. A screen that
opens an archived run or an FCN contract keeps using that object's own input
date. The legacy standalone Advanced Risk example cases use their configured
input dates. Calculations show the Lordicon wand when the animation is reachable
and a local wand when offline. Reduced-motion and touch users retain the
standard calculation status without a pointer overlay.

### Local DuckDB archive

Install the archive dependency in the same Python environment that runs MM:

```powershell
& 'C:\MM\MM-ORE-Workbench\.venv314\Scripts\python.exe' -m pip install -r .\FrontEnd\TradeWorkbench\requirements-archive.txt
```

MM creates `FrontEnd/TradeWorkbench/.mm_data/mm.duckdb` at startup. Set
`MM_ARCHIVE_DB` before starting MM to use another local path. Use one workbench
process per DuckDB file. SQLite remains the source for booking, application
workflows and authentication. DuckDB is a queryable companion archive and
does not store the login database.

| Schema | Contents |
| --- | --- |
| `inputs` | Observed booked-trade versions and exact ORE portfolio XML |
| `models` | Content-addressed ORE XML files and configuration manifests |
| `market` | Dated sample and effective snapshots, quotes and fixings with source and ordinal |
| `results` | ORE runs linked to inputs, per-run reports and saved MM objects |

At startup and after relevant writes, MM backfills committed records from the
existing SQLite stores. Completed background runs also trigger a backfill.
New ORE valuations archive the market and model files used for that run.
Older reports only contain the detail retained by their original module.
If the companion archive is unavailable, MM logs the error and preserves its
operational records. The archive contains trade and market data and should use
the same local file permissions and backup controls as the trade book.

Run this command from the repository root to backfill independently:

```powershell
& 'C:\MM\MM-ORE-Workbench\.venv314\Scripts\python.exe' .\FrontEnd\TradeWorkbench\archive_store.py
```

For example, join native runs to their snapshot and identify the reports saved
for that run:

```sql
SELECT r.run_id, r.as_of, m.source, p.report_name, p.row_count
FROM results.ore_runs AS r
JOIN market.snapshots AS m USING (snapshot_id)
JOIN results.ore_reports AS p USING (run_id)
ORDER BY r.archived_at DESC;
```
