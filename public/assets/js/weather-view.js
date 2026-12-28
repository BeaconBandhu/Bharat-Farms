// Weather block shared by the weather page and the field report, plus place search.
(function () {
  BF.showWeather = async function (el, lat, lon, name) {
    BF.busy(el, "Getting the weather");
    try {
      var w = await BF.api.get("/api/weather?lat=" + lat + "&lon=" + lon);
      var c = w.current;
      el.innerHTML =
        "<h2>" + BF.esc(name || w.location) + "</h2>" +
        '<div class="now"><span class="deg">' + Math.round(c.temp) + "°C</span><div><strong>" + BF.esc(c.condition) + "</strong><br>" +
        '<span class="muted">Feels like ' + Math.round(c.feels_like) + "°C. Humidity " + c.humidity + "%. Wind " + c.wind_kmh + " km/h.</span></div></div>" +
        '<div class="notice mt-3"><strong>For your field work</strong><ul class="mb-0">' + w.advice.map(function (a) { return "<li>" + BF.esc(a) + "</li>"; }).join("") + "</ul></div>" +
        '<div class="days">' + w.forecast.map(function (d) {
          var day = new Date(d.date + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short", day: "numeric" });
          return '<div class="day"><span class="muted">' + day + "</span><b>" + Math.round(d.temp_max) + "° / " + Math.round(d.temp_min) + "°</b>" + BF.esc(d.condition) +
            (d.rain_chance != null ? "<br><span class='muted'>Rain " + d.rain_chance + "%" + (d.rain_mm >= 1 ? ", " + Math.round(d.rain_mm) + " mm" : "") + "</span>" : "") + "</div>";
        }).join("") + '</div><p class="small-note mt-2">Source: ' + BF.esc(w.source) + "</p>";
    } catch (e) { BF.fail(el, e.message); }
  };
})();
