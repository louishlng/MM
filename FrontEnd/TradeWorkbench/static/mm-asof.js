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

  const header = document.querySelector("#mainContent .topbar");
  if (!header) return;
  let actions = header.querySelector(".top-actions");
  if (!actions) {
    actions = document.createElement("div");
    actions.className = "top-actions";
    header.append(actions);
  }
  const prior = actions.querySelector(".date-pill");
  const pill = prior || document.createElement("div");
  pill.classList.add("date-pill", "mm-asof");
  // Keep the module's existing date node for its result-update handlers.
  const resultDate = prior?.querySelector("strong[id]");
  pill.innerHTML = '<label for="mmMarketDate">AS OF</label>' +
    '<select id="mmMarketDate" aria-label="Market as of date">' +
    '<option value="2025-02-10">2025-02-10</option>' +
    '<option value="2026-02-16">2026-02-16 · Synthetic</option></select>';
  if (resultDate) {
    resultDate.hidden = true;
    pill.append(resultDate);
  }
  if (!prior) actions.prepend(pill);
  const select = document.getElementById("mmMarketDate");
  select.value = selected;
  select.addEventListener("change", () => {
    try { sessionStorage.setItem("mm-market-asof", select.value); } catch (_) {}
    params.set("date", select.value);
    if (select.value === demo) select.title = "Synthetic demo market";
    if (location.pathname.startsWith("/market-data") && !location.pathname.endsWith("/fixings")) {
      params.delete("record");
      params.delete("asOf");
    }
    location.assign(location.pathname + "?" + params + location.hash);
  });
})();
