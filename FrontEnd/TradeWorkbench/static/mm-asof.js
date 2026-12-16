(() => {
  const original = "2025-02-10";
  const demo = "2026-02-16";
  const dates = new Set([original, demo]);
  const params = new URLSearchParams(location.search);
  const quoteDate = location.pathname.startsWith("/market-data") && params.get("asOf");
  let saved;
  try { saved = sessionStorage.getItem("mm-market-asof"); } catch (_) {}
  const selected = [params.get("date"), quoteDate, saved].find(date => dates.has(date)) || original;
  window.mmMarket = Object.freeze({
    date: selected,
    storageKey(date = selected) {
      return date === original ? "mm-market-edits-v12" : "mm-market-edits-v12:" + date;
    },
    edits(date = selected) {
      try {
        const values = JSON.parse(sessionStorage.getItem(this.storageKey(date)) || "{}");
        return values && typeof values === "object" && !Array.isArray(values) ? values : {};
      } catch (_) { return {}; }
    },
    url(path, date = selected) {
      const url = new URL(path, location.origin);
      url.searchParams.set("date", date);
      return url.pathname + url.search;
    }
  });

  if (!["/", "/trade-blotter", "/risk-control", "/market-governance", "/portfolio-risk"].includes(location.pathname)
      && !location.pathname.startsWith("/market-data")) return;
  const bar = document.createElement("div");
  bar.className = "mm-asof-toolbar";
  bar.innerHTML = '<label for="mmMarketDate">Market as of</label> <select id="mmMarketDate">' +
    '<option value="2025-02-10">10 Feb 2025 · Original</option>' +
    '<option value="2026-02-16">16 Feb 2026 · Synthetic demo</option></select>';
  document.getElementById("mainContent").prepend(bar);
  const select = document.getElementById("mmMarketDate");
  select.value = selected;
  select.addEventListener("change", () => {
    try { sessionStorage.setItem("mm-market-asof", select.value); } catch (_) {}
    params.set("date", select.value);
    if (location.pathname.startsWith("/market-data") && !location.pathname.endsWith("/fixings")) {
      params.delete("record");
      params.delete("asOf");
    }
    location.assign(location.pathname + "?" + params + location.hash);
  });
})();
