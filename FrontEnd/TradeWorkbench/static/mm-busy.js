(() => {
  const active = new Set();
  let requests = 0, pointer = false;
  const root = document.documentElement;
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  const indicator = document.createElement("div");
  indicator.className = "mm-busy-wand";
  indicator.setAttribute("aria-hidden", "true");
  indicator.textContent = "🪄";
  document.body.append(indicator);
  const jobs = new Map([
    ["/api/advanced-risk/run", "/api/advanced-risk/job/"],
    ["/api/portfolio-risk/run", "/api/portfolio-risk/job/"],
    ["/api/stress/run", "/api/stress/job/"],
    ["/api/institution/batch", "/api/institution/job/"]
  ]);
  const actions = new Set([
    "/api/price", "/api/price-product", "/api/blotter/value", "/api/control/preview",
    "/api/control/capture", "/api/advanced-risk/book-var", "/api/governance/pnl",
    "/api/governance/ipv", "/api/governance/calibration", "/api/governance/reconcile",
    "/api/structured/price", "/api/structured/surface", "/api/ccr/current",
    "/api/ccr/exposure", "/api/ccr/liquidity", "/api/institution/capital",
    "/api/institution/validation", ...jobs.keys()
  ]);
  function paint() {
    const busy = requests > 0 || active.size > 0;
    root.classList.toggle("mm-calculating", busy);
    root.classList.toggle("mm-wand-pointer", busy && pointer && !reduce.matches);
    const main = document.getElementById("mainContent");
    if (busy) main?.setAttribute("aria-busy", "true");
    else main?.removeAttribute("aria-busy");
  }
  document.addEventListener("pointermove", event => {
    pointer = event.pointerType === "mouse";
    if (pointer) {
      indicator.style.transform = `translate(${event.clientX + 3}px,${event.clientY + 3}px)`;
    }
    if (requests || active.size) paint();
  }, {passive: true});
  document.documentElement.addEventListener("pointerleave", () => { pointer = false; paint(); });
  reduce.addEventListener("change", paint);

  // The requested animation replaces the local wand when available.
  if (!reduce.matches) {
    let started = false;
    const load = () => {
      if (started) return;
      started = true;
      const image = new Image();
      image.alt = "";
      image.referrerPolicy = "no-referrer";
      image.onload = () => indicator.replaceChildren(image);
      image.src = "https://media.lordicon.com/icons/wired/gradient/2844-magic-wand.gif";
    };
    const observer = new MutationObserver(() => {
      if (root.classList.contains("mm-wand-pointer")) { observer.disconnect(); load(); }
    });
    observer.observe(root, {attributes: true, attributeFilter: ["class"]});
  }

  const previous = window.fetch.bind(window);
  window.fetch = async (input, options) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    if (url.origin !== location.origin) return previous(input, options);
    const method = (options?.method || (input instanceof Request ? input.method : "GET")).toUpperCase();
    const key = url.pathname;
    const watching = method === "GET" && [...jobs.values()].some(prefix => key.startsWith(prefix));
    const calculate = method === "POST" && actions.has(key);
    if (!calculate && !watching) return previous(input, options);
    if (calculate) requests += 1;
    paint();
    try {
      const response = await previous(input, options);
      if (watching || (response.ok && jobs.has(key))) {
        try {
          const data = await response.clone().json();
          const pending = response.ok && ["queued", "running"].includes(data.state);
          if (watching) {
            if (pending) active.add(key);
            else active.delete(key);
          } else if (data.jobId && (pending || response.status === 202)) {
            active.add(jobs.get(key) + encodeURIComponent(data.jobId));
          }
        } catch (_) { if (watching) active.delete(key); }
      }
      return response;
    } catch (error) {
      if (watching) active.delete(key);
      throw error;
    } finally {
      if (calculate) requests -= 1;
      paint();
    }
  };
  // Navigation and bfcache restore must never leave the page in a busy state.
  window.addEventListener("pageshow", event => {
    if (event.persisted) { active.clear(); paint(); }
  });
})();
