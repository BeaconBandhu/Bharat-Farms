// Live rates on the home page board, kept for 30 minutes per visit.
(async function () {
  var el = document.getElementById("home-board");
  var saved = null;
  try { saved = JSON.parse(sessionStorage.getItem("bf_board")); } catch (e) {}
  var rows = saved && Date.now() - saved.at < 18e5 ? saved.rows : null;
  if (!rows) {
    rows = (await Promise.all(["Onion", "Tomato", "Wheat"].map(async function (c) {
      try {
        var q = await BF.api.get("/api/prices?commodity=" + c);
        return q.available ? { commodity: c, quote: q } : null;
      } catch (e) { return null; }
    }))).filter(Boolean);
    if (rows.length) try { sessionStorage.setItem("bf_board", JSON.stringify({ at: Date.now(), rows: rows })); } catch (e) {}
  }
  el.innerHTML = rows.length
    ? BF.boardRows(rows)
    : "<p>The government price service is not answering right now. Try the prices page in a few minutes.</p>";
})();
