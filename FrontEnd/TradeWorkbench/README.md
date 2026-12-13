# Pricer v1.1.0 - multi-asset sample workbench

Local ORE-backed single-deal valuation with a dark trading-terminal UI. The catalogue is generated from the existing `Examples/Products/Example_Trades` XML files. It does not synthesize instrument prices.

## Run

From the repository root with Python 3.14 and the ORE Python package installed:

```powershell
.\.venv314\Scripts\python.exe .\FrontEnd\TradeWorkbench\workbench_server.py
```

Open http://127.0.0.1:8765/. The catalogue and historical market snapshot load automatically. Choose an asset class and instrument, edit the trade fields if needed, select reporting currency, and run the valuation. Use the Market Data family selector, search box and pagination to find quotes; edits affect the next run only. Quote values are displayed in native ORE units (rates are decimals unless the quote specifies another convention).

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
- GET /api/health: binding availability

The original single-swap API remains available for existing clients. The sample pricer uses the Products example configuration independently of the original API example.
