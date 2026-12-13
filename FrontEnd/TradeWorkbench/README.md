# ORE Trade Workbench

A local single-trade valuation screen for the ORE fork. The screen books a vanilla fixed-versus-floating swap, accepts ORE market and fixing files, runs ORE through the Python bindings, and displays the returned NPV, cashflow and curve reports.

## Run locally

From the repository root:

1. Install Flask in the Python environment that has this fork's ORE Python bindings:

   python -m pip install flask

2. Start the workbench:

   python FrontEnd/TradeWorkbench/workbench_server.py

3. Open http://127.0.0.1:8765.

The server looks for the reference XML configuration files in Examples/ORE-API/Input. To use another compatible ORE configuration folder, pass --input-dir.

## Try the included example

Select **Load ORE example** to load the fork's 5 February 2016 market and fixing files. The default trade is based on the EUR 10 million, 20-year swap example in Examples/ORE-Python/Input/portfolio_swap.xml.

## Input and output mapping

- Trade form fields are serialized to an ORE Portfolio XML document using TradeType=Swap and two LegData blocks.
- Market and fixing data are passed as ORE's dated quote/fixing text files.
- The runner copies the selected configuration XML into an isolated temporary run directory.
- The ORE run activates NPV, cashflow and curve reports. The right panel renders the data returned by OREApp.getReportNames() and OREApp.getReport().

The example market snapshot is historical training data. For a meaningful valuation, use a market file and fixing set consistent with the selected valuation date, configured quote labels, conventions and curve configuration.

This first screen supports standard single-currency fixed-versus-floating swaps. Sensitivity, stress, portfolio, exposure and XVA views are not enabled in this initial workbench.
