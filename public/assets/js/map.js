// Draw a field on satellite imagery and save it (Leaflet + Geoman).
(function () {
  var map = L.map("map").setView([22, 79], 5);
  var photo = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", {
    maxZoom: 19, maxNativeZoom: 17, attribution: "Imagery &copy; Esri, Maxar, Earthstar Geographics",
  }).addTo(map);
  var names = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}", {
    maxZoom: 19, maxNativeZoom: 16,
  }).addTo(map);
  var street = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap contributors" });
  L.control.layers({ "Satellite": photo, "Street map": street }, { "Place names": names }).addTo(map);
  L.control.scale({ imperial: false }).addTo(map);

  var HELP = "Press Start drawing, then tap each corner of your field. Tap the first corner again to finish.";
  var drawn = null, saved = L.featureGroup().addTo(map);
  var lockBtn = document.getElementById("lock-btn"), drawBtn = document.getElementById("draw");
  var meta = document.getElementById("plot-meta"), list = document.getElementById("plot-list");
  var look = { color: "#f6c42c", weight: 3, fillOpacity: 0.2 };

  BF.placeFinder(function (lat, lon) { map.setView([lat, lon], 16); });

  function hectares(pts) {
    var R = 6378137, rad = Math.PI / 180, sum = 0;
    pts.forEach(function (a, i) {
      var b = pts[(i + 1) % pts.length];
      sum += (b.lng - a.lng) * rad * (2 + Math.sin(a.lat * rad) + Math.sin(b.lat * rad));
    });
    return Math.abs((sum * R * R) / 2) / 10000;
  }
  function measure() {
    meta.textContent = "About " + BF.fmt.area(hectares(drawn.getLatLngs()[0])) + ". Drag the corners to adjust.";
    lockBtn.disabled = false;
  }

  drawBtn.addEventListener("click", function () {
    if (map.pm.globalDrawModeEnabled()) { map.pm.disableDraw(); return; }
    if (drawn) { map.removeLayer(drawn); drawn = null; lockBtn.disabled = true; }
    if (map.getZoom() < 14) BF.toast("Zoom in until you can see your field, then tap its corners.");
    meta.textContent = HELP;
    map.pm.enableDraw("Polygon", { snappable: false, pathOptions: look, templineStyle: look, hintlineStyle: look, tooltips: false });
  });
  map.on("pm:globaldrawmodetoggled", function (e) {
    drawBtn.textContent = e.enabled ? "Cancel drawing" : drawn ? "Draw again" : "Start drawing";
  });
  map.on("pm:create", function (e) {
    drawn = e.layer;
    drawBtn.textContent = "Draw again";
    drawn.pm.enable({ allowSelfIntersection: false });
    drawn.on("pm:edit", measure);
    measure();
  });

  lockBtn.addEventListener("click", async function () {
    if (!drawn) return;
    lockBtn.disabled = true;
    lockBtn.textContent = "Saving";
    try {
      var r = await BF.api.post("/api/plots", {
        name: document.getElementById("plot-name").value || "My field", geojson: drawn.toGeoJSON(),
      });
      location.href = "plot.html?id=" + r.id;
    } catch (e) {
      BF.toast(e.message);
      lockBtn.disabled = false;
      lockBtn.textContent = "Save field and get report";
    }
  });

  async function load() {
    try {
      var plots = await BF.api.get("/api/plots");
      saved.clearLayers();
      list.innerHTML = plots.length ? '<ul class="rows"></ul>' : "No fields saved yet.";
      plots.forEach(function (p) {
        L.geoJSON(p.geojson, { pmIgnore: true, style: { color: "#fff", weight: 2, fillOpacity: 0.15 } })
          .bindPopup('<a href="plot.html?id=' + p.id + '">Open report for ' + BF.esc(p.name) + "</a>").addTo(saved);
        var li = document.createElement("li");
        li.innerHTML = '<a href="plot.html?id=' + p.id + '"><strong>' + BF.esc(p.name) + "</strong></a><br>" +
          BF.esc([p.district, p.state].filter(Boolean).join(", ")) + "<br>" + BF.fmt.area(p.area_hectares) +
          '<br><button class="btn btn-link p-0">Delete</button>';
        li.querySelector("button").addEventListener("click", async function () {
          if (!confirm("Delete " + p.name + " and its report?")) return;
          try { await BF.api.del("/api/plots/" + p.id); load(); } catch (e) { BF.toast(e.message); }
        });
        list.firstChild.appendChild(li);
      });
      if (plots.length) map.fitBounds(saved.getBounds().pad(0.4), { maxZoom: 16 });
    } catch (e) { BF.fail(list, e.message); }
  }
  load();
})();
