# MM v2.0 usability benchmark and validation record

Date: 2026-12-14. Build target: `pricer-v2.0.0`. This is a task-oriented
benchmark against publicly documented capabilities, not a clone, comparative
timing study, licensed vendor UI test or bank user acceptance test.

## Public reference platforms

- [Murex MX.3 enterprise risk management](https://www.murex.com/en/solutions/business-solutions/enterprise-risk-management):
  multidimensional investigation of positions and underlying inputs, market-risk
  scenarios, P&L, centralized controls and recomputation.
- [Nasdaq Calypso middle office and trading risk](https://www.nasdaq.com/products/fintech/calypso/middle-office-trading-risk):
  integrated pre-deal and EOD risk, P&L explanations, stress, limits and collateral.
- [MSCI RiskMetrics RiskManager](https://www.msci.com/data-and-analytics/risk-management-solutions/riskmetrics-riskmanager):
  portfolio/factor/market and counterparty risk, liquidity, stress and delivery of
  results through reporting/data interfaces.

These vendor statements describe functional workflows, not measured competitor
interface scores. MM uses its own visual identity.

| Task benchmark | v2.0 MM enhancement | Evidence / limitation |
|---|---|---|
| Start from one risk context and see coverage | Institutional workspace, snapshot context, explicit coverage, cross-links | Jinja/HTTP fixture renders; live book not tested |
| Find module and investigate exposure by detail | Searchable collapsible menu, drill-down, sort headers, context-preserving links | Rendered DOM link and ID checks; interactive browser test blocked |
| Understand a loss/exception | Saved evidence pack and read-only deterministic assistant, separate unavailable states | Core pack design/fixture; no LLM or real vendor interactive test |
| Stress or pre-deal without booking | Existing actual replay/preview engine with background progress and complete/partial states | Dependency-free scenario and control tests; ORE repricing not executed |
| Review and reproduce an EOD batch | Versioned snapshot replay batch, progress/cancel and saved exceptions | Source and core tests, actual runtime pending |
| Independent risk review | Benchmark mark tests, differing reviewer evidence, optional local role gate | Capital/access unit tests; authenticated Flask session testing pending |
| Regulatory components | Explicit mapped input, attestation, bounded capital kernels, clear missing items | Synthetic mathematical checks; no ISDA certification or jurisdictional validation |
| Compact/accessibility | Labels, single-row scrollable filters, active navigation, sortable new tables, two themes | Rendered HTML/JS syntax audit, live layout/contrast test pending |

## Findings and repairs

1. Advanced Risk's report search lacked an explicit programmatic label; fixed.
2. Capital BA-CVA CSV input lacked an explicit programmatic label; fixed.
3. v1.9 saved CURRENT CCR reports could overwrite header identity with exposure
   summary; corrected separate header/metricsSummary and reconstruct older
   report identity from matching audit evidence when available, without
   overwriting archives. Added core regression.
4. Cross-module snapshot choices required repeated selection; retain workspace
   context in the browser and pass exact capture IDs to investigation pages.
5. Dense report tables lacked general keyboard-sort controls; new common
   renderer adds sortable headers, aria-sort and missing values last.
6. Explicit local authentication state and read-only investigation permissions;
   operator/reviewer identity, CSRF and authenticated action audit in opt-in mode.
7. Capital screens require explicit inputs/attestation, with bounded scope;
   missing external components do not produce a full charge.

## Performed checks

- 13 actual Jinja page templates rendered through a **local in-process HTTP
  fixture** (no Flask/ORE): all routes return HTTP 200, one active navigation
  item per page, no duplicate static IDs, no missing static form labels,
  no broken internal navigation links after repairs.
- Isolated HTTP test calls the actual SA-CCR arithmetic kernel, not the Flask
  endpoint: synthetic V=100, C=20, add-on=50 results in EAD=182.
- Dependency-free regression suite, Python compilation, Jinja parsing and
  JavaScript syntax checks. Synthetic fixtures are not production data.
- Attempted Playwright Chromium browser launch; the Chromium wrapper exists but
  its executable is absent. Tried the cloud browser; the fixture loopback
  connection was refused. Flask installation also failed because the package
  download endpoint timed out. **No live browser or visual/responsive test pass
  is claimed.** Vendor live UIs were not accessed.
- Browser test source is included for follow-up on a machine with browser
  binaries. It tests theme persistence, keyboard navigation, context
  transfer, guided tabs, missing-input recovery, actual arithmetic via fixture,
  mobile overflow, and JS exceptions.

## Re-run

From `FrontEnd/TradeWorkbench`:
```text
python -m unittest test_control_core test_governance_core test_lifecycle_core test_stress_core test_counterparty_core test_capital_core test_access_core -v
python tests/ui_contract.py
# In separate shells, where Jinja2, Node, Playwright and browser are installed:
python tests/ui_fixture.py
node tests/usability_test.cjs
```
The isolated fixture binds localhost:8877, contains only synthetic/archived
sample data and never modifies a real trade book. Set MM_PLAYWRIGHT_MODULE and
MM_CHROMIUM if Playwright/browser are installed at nonstandard paths. Actual
MM Windows end-to-end ORE, permissions, error recovery, visual and model
benchmark/UAT remains necessary before production use.
