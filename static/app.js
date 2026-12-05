(() => {
  const $ = (s, r = document) => r.querySelector(s);
  // Build DOM nodes with textContent only, so text from store listings can never inject HTML.
  const h = (tag, props = {}, ...kids) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v == null || v === false) continue;
      k === "class" ? (e.className = v) : e.setAttribute(k, v);
    }
    kids.flat().forEach(c => { if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c))); });
    return e;
  };
  const fmt = n => (n == null ? "–" : "₹" + Number(n).toLocaleString("en-IN", { maximumFractionDigits: 2 }));
  const when = iso => new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const safeUrl = u => (/^https?:\/\//i.test(u || "") ? u : null);
  const COLORS = ["#4f46e5", "#0d9488", "#d97706", "#db2777", "#2563eb", "#7c3aed", "#65a30d", "#dc2626"];
  let compareChart, historyChart;

  // ---------- history (used on the home page and the product page) ----------
  function statCard(label, value, sub) {
    return h("div", { class: "stat" }, h("small", {}, label), h("b", {}, value), sub ? h("small", {}, sub) : null);
  }
  function drawStats(el, st) {
    el.replaceChildren();
    if (!st || !st.count) return;
    el.append(
      statCard("Lowest recorded", fmt(st.low.price), `${st.low.store} · ${when(st.low.when)}`),
      statCard("Highest recorded", fmt(st.high.price), `${st.high.store} · ${when(st.high.when)}`),
      statCard("Average recorded", fmt(st.avg)),
      statCard("Records", String(st.count)));
  }
  async function loadHistory(pid) {
    const canvas = $("#historyChart"), note = $("#historyNote"), statsEl = $("#historyStats");
    let data;
    try {
      const res = await fetch(`/api/history/${pid}`);
      data = await res.json();
    } catch (e) { note.textContent = "Could not load price history."; return; }
    drawStats(statsEl, data.stats);
    const names = Object.keys(data.series);
    const all = names.flatMap(n => data.series[n].map(p => Date.parse(p.x)));
    if (historyChart) historyChart.destroy();
    if (!all.length) { note.textContent = "No price history yet."; return; }
    let min = Math.min(...all), max = Math.max(...all);
    if (max - min < 3600e3) { min -= 6 * 3600e3; max += 6 * 3600e3; }
    const short = max - min < 2 * 86400e3;
    historyChart = new Chart(canvas, {
      type: "scatter",
      data: { datasets: names.map((n, i) => ({
        label: n, showLine: true, tension: 0.25, borderWidth: 2.5, pointRadius: 4, pointHoverRadius: 6,
        borderColor: COLORS[i % 8], backgroundColor: COLORS[i % 8],
        data: data.series[n].map(p => ({ x: Date.parse(p.x), y: p.y })) })) },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { tooltip: { callbacks: {
          title: items => when(items[0].parsed.x),
          label: c => ` ${c.dataset.label}: ${fmt(c.parsed.y)}` } } },
        scales: {
          x: { type: "linear", min, max, title: { display: true, text: "Date" },
               ticks: { maxTicksLimit: 6, callback: v => short
                 ? new Date(v).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" })
                 : new Date(v).toLocaleDateString("en-IN", { day: "numeric", month: "short" }) } },
          y: { title: { display: true, text: "Price (₹)" }, ticks: { callback: v => "₹" + Number(v).toLocaleString("en-IN") } } } }
    });
    const single = names.every(n => data.series[n].length < 2);
    note.textContent = single
      ? "History starts with your first fetched price. Compare again later to see how prices change."
      : "";
    const table = $("#changesTable");
    if (table) {
      table.replaceChildren(h("tr", {}, ["Store", "Change", "From", "To", "When"].map(t => h("th", {}, t))));
      if (!data.changes.length) table.append(h("tr", {}, h("td", { colspan: 5 }, "No price changes recorded yet.")));
      data.changes.forEach(c => table.append(h("tr", {},
        h("td", {}, c.store),
        h("td", { class: c.change > 0 ? "up" : c.change < 0 ? "down" : "" },
          `${c.change > 0 ? "▲" : c.change < 0 ? "▼" : ""} ${fmt(Math.abs(c.change))}${c.percent != null ? ` (${c.percent}%)` : ""}`),
        h("td", {}, fmt(c.from)), h("td", {}, fmt(c.to)), h("td", {}, when(c.when)))));
    }
  }

  // ---------- compare form ----------
  const form = $("#compareForm");
  if (form) {
    const rows = $("#storeRows");
    const values = () => [...rows.querySelectorAll("input")].map(i => i.value.trim()).filter(Boolean);
    const syncChips = () => {
      const have = values().map(v => v.toLowerCase());
      document.querySelectorAll(".chip").forEach(c => c.classList.toggle("on", have.includes(c.dataset.store.toLowerCase())));
    };
    function addRow(v = "") {
      const input = h("input", { list: "storeList", placeholder: "Store name", maxlength: "40", "aria-label": "Store name" });
      input.value = v;
      input.addEventListener("input", syncChips);
      const rm = h("button", { type: "button", class: "rm", "aria-label": "Remove store" }, "×");
      const row = h("div", { class: "store-row" }, input, rm);
      rm.onclick = () => { row.remove(); syncChips(); };
      rows.append(row);
      return input;
    }
    addRow();
    $("#addStore").onclick = () => addRow().focus();
    document.querySelectorAll(".chip").forEach(chip => chip.onclick = () => {
      const name = chip.dataset.store;
      const hit = [...rows.querySelectorAll("input")].find(i => i.value.trim().toLowerCase() === name.toLowerCase());
      if (hit) { hit.parentElement.remove(); }
      else {
        const empty = [...rows.querySelectorAll("input")].find(i => !i.value.trim());
        (empty || addRow()).value = name;
      }
      syncChips();
    });

    const status = $("#status"), alerts = $("#alerts"), results = $("#results"), btn = $("#compareBtn");
    const alertBox = (text, kind) => alerts.append(h("div", { class: `alert ${kind}`, role: "alert" }, text));

    form.addEventListener("submit", async ev => {
      ev.preventDefault();
      alerts.replaceChildren(); results.hidden = true;
      const stores = values();
      if (!stores.length) { alertBox("Add at least one store, for example Amazon.", "error"); return; }
      btn.disabled = true; status.hidden = false; status.textContent = "Fetching live prices… this can take a few seconds.";
      try {
        const res = await fetch("/api/compare", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ product: $("#product").value, stores }) });
        const data = await res.json();
        if (!res.ok) alertBox(data.error || "Something went wrong.", "error");
        else render(data);
      } catch (e) { alertBox("Could not reach the PricePulse server. Is it still running?", "error"); }
      btn.disabled = false; status.hidden = true;
    });

    function offerPill(o) {
      return h("div", { class: "pill" + (o.conditional ? " cond" : "") }, o.text,
        o.conditional && o.note ? h("small", {}, o.note) : null);
    }
    function storeCard(s) {
      const card = h("article", { class: "card store" + (s.is_best ? " best" : "") + (s.status !== "ok" ? " muted-card" : "") });
      card.append(h("div", { class: "row" }, h("h3", {}, s.store), s.is_best ? h("span", { class: "badge" }, "Lowest price") : null));
      if (s.status !== "ok") { card.append(h("p", { class: "msg" }, s.message)); if (s.title) card.append(h("p", { class: "title" }, s.title)); return card; }
      if (s.title) card.append(h("p", { class: "title", title: s.title }, s.title));
      const general = s.general_offers.map(o => o.text).join(", ") || "None listed";
      card.append(h("div", { class: "kv" },
        h("div", {}, h("span", {}, "Original price"), s.original_price ? h("s", {}, fmt(s.original_price)) : h("span", {}, "Not listed")),
        h("div", {}, h("span", {}, "Discounted price"), h("b", {}, fmt(s.price))),
        h("div", {}, h("span", {}, "Applicable offer"), h("span", {}, general)),
        s.shipping ? h("div", {}, h("span", {}, "Shipping"), h("span", {}, "+ " + fmt(s.shipping))) : null,
        h("div", { class: "final" }, h("span", {}, "Effective final price"), h("span", {}, fmt(s.effective_price)))));
      if (s.conditional_offers.length) {
        card.append(h("div", { class: "offers" }, h("h4", {}, "Conditional offers (not guaranteed)"), s.conditional_offers.map(offerPill)));
        if (s.price_with_offer != null) card.append(h("p", { class: "msg" }, `With “${s.best_offer_text}”, if you are eligible: ${fmt(s.price_with_offer)}`));
      }
      const url = safeUrl(s.link);
      if (url) card.append(h("a", { class: "btn", href: url, target: "_blank", rel: "noopener noreferrer" },
        s.link_is_google ? "View listing on Google Shopping" : `View at ${s.store}`));
      return card;
    }
    function render(d) {
      (d.notes || []).forEach(n => alertBox(n, "info"));
      results.hidden = false;
      const m = $("#matched"); m.replaceChildren();
      if (d.matched) {
        const img = safeUrl(d.matched.thumbnail);
        m.hidden = false;
        const pic = img ? h("img", { src: img, alt: "", referrerpolicy: "no-referrer" }) : null;
        if (pic) pic.addEventListener("error", () => pic.remove());
        m.append(pic,
          h("div", {}, h("div", { class: "muted" }, "Matched product"), h("div", { class: "t" }, d.matched.title || d.product),
            h("div", { class: "muted" }, `Fetched ${when(d.fetched_at)}${d.cached ? " (recent result reused)" : ""}` +
              (d.saved ? ` · ${d.saved} price record${d.saved > 1 ? "s" : ""} added to history` : ""))));
      } else m.hidden = true;

      const bd = $("#bestDeal"); bd.replaceChildren();
      const s = d.summary, best = d.stores.find(x => x.is_best);
      if (s && best) {
        const url = safeUrl(best.link);
        bd.append(h("div", { class: "card best-deal" },
          h("div", {}, h("span", { class: "eyebrow" }, "Best deal"), h("h2", {}, best.store), h("div", { class: "muted" }, best.title || "")),
          h("div", { class: "bd-price" }, h("span", { class: "big" }, fmt(best.effective_price)), h("span", { class: "muted" }, "effective price")),
          h("div", { class: "bd-extra" },
            s.compared > 1 ? h("div", {}, `Potential saving: `, h("b", {}, fmt(s.difference)),
              ` compared with ${s.highest.store} (${fmt(s.highest.price)}).`) : null,
            s.best_with_offer ? h("div", { class: "muted" }, `Conditional: with “${s.best_with_offer.offer}”, ${s.best_with_offer.store} could be ${fmt(s.best_with_offer.price)} if you are eligible.`) : null,
            url ? h("a", { class: "link", href: url, target: "_blank", rel: "noopener noreferrer" }, `Go to ${best.store} →`) : null)));
      }
      const grid = $("#storeGrid"); grid.replaceChildren(...d.stores.map(storeCard));

      const charts = document.querySelector(".charts");
      charts.hidden = !s;
      if (!s) return;
      const ok = d.stores.filter(x => x.status === "ok");
      if (compareChart) compareChart.destroy();
      compareChart = new Chart($("#compareChart"), {
        type: "bar",
        data: { labels: ok.map(x => x.store), datasets: [{ label: "Effective price", data: ok.map(x => x.effective_price),
          backgroundColor: ok.map(x => (x.is_best ? "#16a34a" : "#6366f1")), borderRadius: 8, maxBarThickness: 72 }] },
        options: { responsive: true, maintainAspectRatio: false,
          plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => " " + fmt(c.parsed.y) } } },
          scales: { x: { title: { display: true, text: "Store" } },
                    y: { beginAtZero: true, title: { display: true, text: "Price (₹)" }, ticks: { callback: v => "₹" + Number(v).toLocaleString("en-IN") } } } }
      });
      if (d.product_id) loadHistory(d.product_id);
      results.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    if ($("#product").value) $("#product").focus();
  }

  const hc = $("#historyChart");
  if (hc && hc.dataset.pid) loadHistory(hc.dataset.pid);
})();
