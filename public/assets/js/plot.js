// Field report.
(function () {
  var id = Number(new URLSearchParams(location.search).get("id"));
  if (!id) { location.replace("map.html"); return; }
  BF.currentPlotId = id;
  var $ = function (x) { return document.getElementById(x); };
  var chart = null;

  function greenness(series) {
    $("ndvi").parentNode.hidden = !series.length;
    $("ndvi-none").hidden = !!series.length;
    $("ndvi-none").textContent = "No clear satellite readings for this field yet. Press Update report to try again.";
    if (chart) chart.destroy();
    if (!series.length) return;
    chart = new Chart($("ndvi"), {
      type: "line",
      data: {
        labels: series.map(function (p) { return new Date(p.date).toLocaleDateString("en-IN", { month: "short", year: "2-digit" }); }),
        datasets: [{ data: series.map(function (p) { return p.ndvi; }), borderColor: "#1b6b43", backgroundColor: "rgba(27,107,67,.14)", fill: true, tension: 0.3, pointRadius: 3 }],
      },
      options: {
        maintainAspectRatio: false, plugins: { legend: { display: false } },
        scales: { x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkipPadding: 18 } }, y: { min: 0, max: 1, title: { display: true, text: "Greenness" } } },
      },
    });
  }

  function soil(s, a) {
    var f = [];
    if (s.moisture_m3_m3 != null) f.push(["Water in topsoil", Math.round(s.moisture_m3_m3 * 100) + "%"]);
    if (s.surface_temp_c != null) f.push(["Soil surface", Math.round(s.surface_temp_c) + "°C"]);
    if (s.temp_10cm_c != null) f.push(["Soil at root depth", Math.round(s.temp_10cm_c) + "°C"]);
    if (a.rain_mm != null) f.push(["Rain, last " + a.days + " days", Math.round(a.rain_mm) + " mm"]);
    if (a.gdd_base10_c != null) f.push(["Growing heat units", Math.round(a.gdd_base10_c).toLocaleString("en-IN")]);
    $("soil-sec").hidden = !f.length;
    $("soil").innerHTML = f.map(function (x) { return "<div><dt>" + x[0] + "</dt><dd>" + x[1] + "</dd></div>"; }).join("");
    $("soil-src").textContent = s.source ? "Estimated by " + s.source + ", not measured in your field." : "";
  }

  function outlook(o) {
    var f = o.forecast || {};
    if (f.direction === "unknown" || f.projected_low == null) return "";
    return "<span class='meta'>Six-week outlook: " + { up: "rising", down: "falling", flat: "steady" }[f.direction] + ", " +
      BF.fmt.inr(Math.round(f.projected_low)) + " to " + BF.fmt.inr(Math.round(f.projected_high)) + " (" + BF.esc(f.confidence) + " confidence)</span>";
  }

  function render(a) {
    $("report").hidden = false;
    greenness(a.ndvi_series);
    $("sat").innerHTML = a.thumbnails.length ? a.thumbnails.slice().reverse().map(function (t) {
      var d = new Date(t.date).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
      return '<figure><img loading="lazy" src="' + BF.esc(t.url) + '" alt="Your field on ' + d + '"><figcaption>' + d + "</figcaption></figure>";
    }).join("") : '<p class="muted">No clear pictures found.</p>';
    $("sat").querySelectorAll("img").forEach(function (i) { i.addEventListener("error", function () { i.closest("figure").remove(); }); });
    soil(a.soil, a.accumulated);
    var sure = { high: ["good", "Very likely"], medium: ["warn", "Likely"], low: ["", "Possible"] };
    $("crop-summary").textContent = a.ai_model ? a.summary_text : "These are the crops most farmers in your state grow. They are not read from your own field.";
    $("crops").innerHTML = a.inferred_crops.map(function (c) {
      var s = sure[c.confidence] || sure.low;
      return "<li><strong>" + BF.esc(c.crop) + '</strong> <span class="tag ' + s[0] + '">' + s[1] + "</span> <span class='muted'>" + BF.esc((c.seasons || []).join(", ")) + "</span>" +
        (a.ai_model ? "<br>" + BF.esc(c.reason) : "") + "</li>";
    }).join("");
    $("outlook").innerHTML = BF.boardRows(a.price_outlook.map(function (o) { return { commodity: o.crop, quote: o.quote, action: outlook(o) }; }));
  }

  async function poll() {
    var note = $("p-note");
    BF.busy(note, "Reading two years of satellite pictures. This takes about half a minute.");
    try {
      var a = await BF.api.get("/api/plots/" + id + "/analysis");
      if (a.status === "pending" || a.status === "running") { setTimeout(poll, 4000); return; }
      $("rerun").hidden = false;
      $("rerun").disabled = false;
      if (a.status === "error") { BF.fail(note, a.error); return; }
      note.innerHTML = "";
      render(a);
    } catch (e) { $("rerun").hidden = false; $("rerun").disabled = false; BF.fail(note, e.message); }
  }

  $("rerun").addEventListener("click", async function () {
    this.disabled = true;
    try { await BF.api.post("/api/plots/" + id + "/reanalyze"); poll(); }
    catch (e) { BF.toast(e.message); this.disabled = false; }
  });

  (async function () {
    try {
      var p = await BF.api.get("/api/plots/" + id);
      $("p-name").textContent = p.name;
      document.title = p.name + " | Bharat Farms";
      $("p-meta").textContent = [p.district, p.state].filter(Boolean).join(", ") + ". " + BF.fmt.area(p.area_hectares) + ".";
      BF.showWeather($("weather"), p.centroid_lat, p.centroid_lon);
      poll();
    } catch (e) {
      $("weather").parentNode.hidden = true;
      BF.fail($("p-note"), e.status === 404 ? "This field is not saved here any more. Go back to My fields and draw it again." : e.message);
    }
  })();
})();
