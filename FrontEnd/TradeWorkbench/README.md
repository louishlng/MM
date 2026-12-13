# MM v1.2.0 - derivatives analytics workbench

MM is the user-facing product brand; the valuation backend continues to use the ORE Python bindings. Version 1.2.0 starts from the fixed v1.1.0 sample workbench commit `1dfcd0090911c1f3b6462a4e4100736703d470cc`.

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

All 118 sample variants are available for examination and valuation attempts. Only the four examples above have been executed as part of this integration verification. Some exotic samples may require different ORE engine versions or configuration; failed runs report the actual engine error. Portfolio risk cards are placeholders and do not calculate sensitivities, stress, VaR, exposure, XVA, margin or capital.

## API

- GET /api/instruments: instrument catalogue
- GET /api/instruments/<sample-id>: original trade and editable leaf fields
- GET /api/product-market: historical snapshot and quote family counts
- POST /api/price-product: selected sample, field edits, market quote overrides and reporting currency
- GET /api/product-fixings: historical fixing observations
- GET /api/health: binding availability

The original single-swap API remains available for existing clients. The sample pricer uses the Products example configuration independently of the original API example.
