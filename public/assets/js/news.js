// Crop news. Fetches by itself when nothing recent is stored.
(function () {
  var $ = function (x) { return document.getElementById(x); };
  var TAG = { positive: ["good", "Good for farmers"], negative: ["bad", "Watch out"] };
  var feed = $("feed"), crops = {};
  BF.status.then(function (s) { $("impact-box").hidden = !s.openai; });

  function addCrops(items) {
    items.forEach(function (n) {
      if (crops[n.crop]) return;
      crops[n.crop] = 1;
      $("f-crop").add(new Option(n.crop, n.crop));
    });
  }

  async function load() {
    var qs = "?crop=" + encodeURIComponent($("f-crop").value) + "&impact=" + $("f-impact").value;
    try {
      var items = await BF.api.get("/api/news" + qs);
      addCrops(items);
      feed.innerHTML = items.length ? '<ul class="rows">' + items.map(function (n) {
        var t = TAG[n.impact];
        // Google News titles end with " - Source"; the source is shown below.
        var tail = " - " + n.source;
        var title = n.source && n.title.slice(-tail.length) === tail ? n.title.slice(0, -tail.length) : n.title;
        var url = /^https?:/.test(n.url) ? n.url : "#";
        return '<li><a class="fs-5 fw-semibold text-decoration-none" target="_blank" rel="noopener" href="' + BF.esc(url) + '">' + BF.esc(title) + "</a> " +
          (t ? '<span class="tag ' + t[0] + '">' + t[1] + "</span>" : "") +
          '<br><span class="muted">' + BF.esc([n.crop, n.source, BF.fmt.day(n.published_at)].filter(Boolean).join(", ")) + "</span>" +
          (n.impact_reason ? "<br>" + BF.esc(n.impact_reason) : "") + "</li>";
      }).join("") + "</ul>" : '<p class="empty">No news matches this choice. Try All crops, or get the latest news.</p>';
      return items;
    } catch (e) { BF.fail(feed, e.message); return null; }
  }

  async function refresh() {
    var b = $("refresh");
    b.disabled = true;
    BF.busy(feed, "Getting the latest news");
    try {
      var r = await BF.api.post("/api/news/refresh", {});
      if (r.targets.length && r.targets.every(function (t) { return t.error; })) BF.toast("The news service did not respond. Showing saved news.");
      await load();
    } catch (e) { BF.fail(feed, e.message); }
    b.disabled = false;
  }

  $("refresh").addEventListener("click", refresh);
  $("f-crop").addEventListener("change", load);
  $("f-impact").addEventListener("change", load);
  BF.busy(feed, "Loading news");
  (async function () {
    var items = await load();
    if (!items) return;
    var last = Number(BF.store.get("news_at")) || 0;
    if (!items.length || Date.now() - last > 6 * 36e5) { BF.store.set("news_at", Date.now()); refresh(); }
  })();
})();
