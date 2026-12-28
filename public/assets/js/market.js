// Mandi prices: rate board, trend chart and followed crops.
(function () {
  var $ = function (x) { return document.getElementById(x); };
  var QUICK = ["Onion", "Tomato", "Potato", "Wheat", "Rice", "Cotton", "Soybean", "Maize", "Gram", "Mustard"];
  var COLORS = ["#1b6b43", "#c26a00", "#2a62a8", "#8b3a78"], DASH = [[], [7, 4], [2, 3], [10, 3, 2, 3]];
  var picked = BF.store.get("crops") || ["Onion", "Tomato", "Wheat"];
  var known = [], chart = null, run = 0, state = $("state");
  BF.fillStates(state, "All India");

  function chips() {
    var all = QUICK.concat(picked.filter(function (c) { return QUICK.indexOf(c) < 0; }));
    $("crops").innerHTML = all.map(function (c) {
      return '<button type="button" class="chip" aria-pressed="' + (picked.indexOf(c) >= 0) + '">' + BF.esc(c) + "</button>";
    }).join("");
    $("crops").querySelectorAll("button").forEach(function (b) { b.addEventListener("click", function () { toggle(b.textContent); }); });
  }
  function toggle(c) {
    var i = picked.indexOf(c);
    if (i >= 0) picked.splice(i, 1);
    else if (picked.length >= 4) { BF.toast("You can show 4 crops at once. Turn one off first."); return; }
    else picked.push(c);
    BF.store.set("crops", picked);
    chips();
    load();
  }

  async function load() {
    var mine = ++run, where = state.value, crops = picked.slice();
    var qs = where ? "&state=" + encodeURIComponent(where) : "";
    $("board-title").textContent = "Latest rates, " + (where || "all India");
    if (!crops.length) { $("board").innerHTML = "<p>Choose a crop to see its price.</p>"; draw([]); return; }
    $("board").innerHTML = '<p class="busy" role="status">Getting prices from the mandis</p>';
    var got = await Promise.all(crops.map(async function (c) {
      try {
        // The first call fetches from Agmarknet; the second reads what it stored.
        var q = await BF.api.get("/api/prices?commodity=" + encodeURIComponent(c) + qs);
        var h = q.available ? await BF.api.get("/api/prices/" + encodeURIComponent(c) + "/history?days=90" + qs) : [];
        return { commodity: c, quote: q.available ? q : null, history: h };
      } catch (e) { return { commodity: c, quote: null, history: [], error: e.message }; }
    }));
    if (mine !== run) return; // a newer choice replaced this one
    got.forEach(function (g) { g.action = '<button class="btn btn-link" data-follow="' + BF.esc(g.commodity) + '">Follow</button>'; });
    var failed = got.filter(function (g) { return g.error; })[0];
    $("board").innerHTML = BF.boardRows(got) + (failed ? "<p class='mt-2 mb-0'>" + BF.esc(failed.error) + "</p>" : "") +
      (got.some(function (g) { return !g.quote; }) && !failed ? "<p class='board-sub mt-2 mb-0'>Not every crop is sold in every state. Try All India for a crop with no recent price.</p>" : "");
    $("board").querySelectorAll("[data-follow]").forEach(function (b) { b.addEventListener("click", function () { follow(b.dataset.follow, b); }); });
    draw(got);
  }

  function draw(got) {
    got = got.filter(function (g) { return g.history.length > 1; });
    $("chart-box").hidden = !got.length;
    $("chart-none").hidden = !!got.length;
    $("chart-none").textContent = "There are not enough past prices to draw a trend for this choice.";
    if (chart) { chart.destroy(); chart = null; }
    if (!got.length) return;
    // Real dates on the axis, so gaps between reports are drawn to scale.
    var at = function (iso) { return new Date(iso + "T00:00:00").getTime(); };
    var short = function (ms) { return new Date(ms).toLocaleDateString("en-IN", { day: "numeric", month: "short" }); };
    chart = new Chart($("chart"), {
      type: "line",
      data: {
        datasets: got.map(function (g, i) {
          return { label: g.commodity, data: g.history.map(function (p) { return { x: at(p.arrival_date), y: p.modal_price }; }), borderColor: COLORS[i], backgroundColor: COLORS[i], borderDash: DASH[i], pointRadius: 3, tension: 0 };
        }),
      },
      options: {
        maintainAspectRatio: false, interaction: { mode: "nearest", intersect: false },
        plugins: { legend: { position: "bottom", labels: { usePointStyle: true, pointStyle: "line" } }, tooltip: { callbacks: { title: function (t) { return short(t[0].parsed.x); } } } },
        scales: { x: { type: "linear", grid: { display: false }, ticks: { stepSize: 14 * 864e5, maxRotation: 0, autoSkipPadding: 18, callback: short } }, y: { beginAtZero: true, title: { display: true, text: "₹ per quintal" } } },
      },
    });
  }

  async function follow(crop, button) {
    button.disabled = true;
    try { await BF.api.post("/api/watchlist", { commodity: crop, state: state.value }); button.textContent = "Following"; watch(); }
    catch (e) { BF.toast(e.message); button.disabled = false; }
  }
  async function watch() {
    var el = $("watch");
    try {
      var items = await BF.api.get("/api/watchlist");
      if (!items.length) { el.innerHTML = '<p class="empty">Press Follow next to a crop to keep it here. Your news and assistant answers will use these crops too.</p>'; return; }
      el.innerHTML = '<div class="board">' + BF.boardRows(items.map(function (w) {
        return { commodity: w.commodity, state: w.state || "All India", quote: w.quote, action: '<button class="btn btn-link" data-del="' + w.id + '">Stop following</button>' };
      })) + "</div>";
      el.querySelectorAll("[data-del]").forEach(function (b) {
        b.addEventListener("click", async function () {
          try { await BF.api.del("/api/watchlist/" + b.dataset.del); watch(); } catch (e) { BF.toast(e.message); }
        });
      });
    } catch (e) { BF.fail(el, e.message); }
  }

  $("add").addEventListener("submit", function (e) {
    e.preventDefault();
    var typed = $("crop").value.trim().toLowerCase();
    if (!typed) return;
    var match = known.filter(function (c) { return c.toLowerCase() === typed; })[0];
    if (!match) { BF.toast("Choose a crop from the list that appears as you type."); return; }
    $("crop").value = "";
    if (picked.indexOf(match) < 0) toggle(match);
  });
  state.addEventListener("change", load);
  BF.api.get("/api/commodities").then(function (r) {
    known = r.commodities;
    $("all-crops").innerHTML = known.map(function (c) { return '<option value="' + BF.esc(c) + '">'; }).join("");
  }).catch(function () {});
  chips();
  load();
  watch();
})();
