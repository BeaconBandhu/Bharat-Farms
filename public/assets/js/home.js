// Live rates on the home page board: nearest mandis, or all India. Kept for 30
// minutes per visit.
(function () {
  var el = document.getElementById("home-board"), sub = document.getElementById("board-sub"), btn = document.getElementById("board-near");

  async function rate(crop, here) {
    try {
      if (here) {
        var n = await BF.api.get("/api/prices/near?commodity=" + crop + "&lat=" + here.lat + "&lon=" + here.lon);
        if (n.available) return { commodity: crop, quote: n };
      }
      var q = await BF.api.get("/api/prices?commodity=" + crop);
      return q.available ? { commodity: crop, quote: q, state: here ? "All India" : "" } : null;
    } catch (e) { return null; }
  }

  async function show(here) {
    var key = here ? here.lat + "," + here.lon : "india", saved = null, rows = null;
    sub.textContent = here ? "Middle price at the mandis closest to you" : "Middle price across mandis reporting in India";
    btn.textContent = here ? "Show all India" : "Show mandis near me";
    btn.hidden = false;
    try { saved = JSON.parse(sessionStorage.getItem("bf_board")); } catch (e) {}
    if (saved && saved.key === key && Date.now() - saved.at < 18e5) rows = saved.rows;
    if (!rows) {
      el.innerHTML = '<p class="busy" role="status">Getting the latest rates</p>';
      rows = (await Promise.all(["Onion", "Tomato", "Wheat"].map(function (c) { return rate(c, here); }))).filter(Boolean);
      if (rows.length) try { sessionStorage.setItem("bf_board", JSON.stringify({ key: key, at: Date.now(), rows: rows })); } catch (e) {}
    }
    el.innerHTML = rows.length
      ? BF.boardRows(rows)
      : "<p>The government price service is not answering right now. Try the prices page in a few minutes.</p>";
  }

  btn.addEventListener("click", async function () {
    btn.disabled = true;
    try {
      if (BF.here()) { BF.store.set("here", null); await show(null); }
      else await show(await BF.locate());
    } catch (e) { BF.toast(e.message); }
    btn.disabled = false;
  });
  BF.hereNow().then(show);
})();
