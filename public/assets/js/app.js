// Shared page chrome (header, footer), status and small rendering helpers.
(function () {
  var BF = (window.BF = window.BF || {});
  var MAIN = [["map.html", "My fields"], ["market.html", "Mandi prices"], ["weather.html", "Weather"], ["news.html", "Crop news"], ["crop-health.html", "Plant check"]];
  var MORE = [["smart-crop.html", "Choose a crop"], ["revenue.html", "Income estimate"], ["speech_stt.html", "Speech to text"]];
  var MARK = '<svg width="30" height="30" viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="11" r="6" fill="#f6c42c"/><path d="M1 30c4-9 9-13 15-13s11 4 15 13z" fill="#1b6b43"/><path d="M16 17v13M16 17C12 20 9 24 7.500 30M16 17c4 3 7 7 8.500 13" stroke="#fff" stroke-width="1.600" fill="none"/></svg>';

  BF.esc = function (s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  };
  BF.status = BF.api.get("/api/status").catch(function () { return {}; });
  BF.STATES = ["Andhra Pradesh", "Assam", "Bihar", "Chhattisgarh", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Odisha", "Punjab", "Rajasthan", "Tamil Nadu", "Telangana", "Uttar Pradesh", "Uttarakhand", "West Bengal"];
  BF.store = {
    get: function (k) { try { return JSON.parse(localStorage.getItem("bf_" + k)); } catch (e) { return null; } },
    set: function (k, v) { try { localStorage.setItem("bf_" + k, JSON.stringify(v)); } catch (e) {} },
  };
  BF.fillStates = function (sel, first) {
    sel.innerHTML = '<option value="">' + first + "</option>" + BF.STATES.map(function (s) { return "<option>" + s + "</option>"; }).join("");
    sel.value = BF.store.get("state") || "";
    sel.addEventListener("change", function () { BF.store.set("state", sel.value); });
  };
  // The visitor's position, asked for only when they want local prices. It is
  // rounded to about 1 km and kept on this device.
  BF.here = function () { return BF.store.get("here"); };
  BF.locate = function () {
    return new Promise(function (done, fail) {
      if (!navigator.geolocation) return fail(new Error("This device cannot share its location."));
      navigator.geolocation.getCurrentPosition(function (p) {
        var at = { lat: +p.coords.latitude.toFixed(2), lon: +p.coords.longitude.toFixed(2), at: Date.now() };
        BF.store.set("here", at);
        done(at);
      }, function (e) {
        fail(new Error(e.code === 1 ? "Location is blocked. Allow it in your browser settings for this site." : "Your location could not be found. Try again outdoors or with GPS on."));
      }, { timeout: 15000, maximumAge: 6e5 });
    });
  };
  // People travel: refresh an old position, without a prompt, if still allowed.
  BF.hereNow = async function () {
    var h = BF.here();
    if (!h || Date.now() - h.at < 36e5) return h;
    try {
      if ((await navigator.permissions.query({ name: "geolocation" })).state === "granted") return await BF.locate();
    } catch (e) {}
    return h;
  };
  BF.busy = function (el, text) { el.innerHTML = '<p class="busy muted" role="status">' + BF.esc(text) + "</p>"; };
  BF.fail = function (el, text) { el.innerHTML = '<p class="error" role="alert">' + BF.esc(text) + "</p>"; };

  // Show a notice on pages that need the AI key when the site has none.
  BF.needsAI = function (el, text, feature) {
    BF.status.then(function (s) {
      if (s[feature || "openai"] === false) el.innerHTML = '<p class="notice">' + BF.esc(text) + "</p>";
    });
  };

  // The mandi rate board. rows: [{commodity, state, quote|null, action?}]
  BF.boardRows = function (rows) {
    var any = rows.some(function (r) { return r.quote && r.quote.change_pct != null; });
    var hide = any ? "" : " hidden"; // no comparison yet, so no empty column
    return "<table><thead><tr><th>Crop</th><th class='num'>₹ per quintal</th><th class='num hide-sm'" + hide + ">Change</th></tr></thead><tbody>" +
      rows.map(function (r) {
        var q = r.quote;
        var meta = q ? BF.esc(q.market) + ", " + BF.fmt.day(q.arrival_date) : "No recent price";
        var chg = "–";
        if (q && q.change_pct != null) {
          var d = BF.fmt.dir(q.change_pct);
          chg = '<span class="' + d + '">' + { up: "Up ", down: "Down ", flat: "Steady " }[d] + Math.abs(q.change_pct).toFixed(1) + "%</span><span class='meta'>since " + BF.fmt.day(q.prev_date) + "</span>";
        }
        return "<tr><td><span class='crop'>" + BF.esc(r.commodity) + "</span><span class='meta'>" + (r.state ? BF.esc(r.state) + ", " : "") + meta + "</span>" + (r.action || "") +
          "</td><td class='num rate'>" + (q ? Math.round(q.modal_price).toLocaleString("en-IN") : "–") + "</td><td class='num hide-sm'" + hide + ">" + chg + "</td></tr>";
      }).join("") + "</tbody></table>";
  };

  function link(item, here) {
    var on = item[0] === here;
    return '<a class="nav-link' + (on ? " active" : "") + '"' + (on ? ' aria-current="page"' : "") + ' href="' + item[0] + '">' + item[1] + "</a>";
  }

  function chrome() {
    var here = location.pathname.split("/").pop() || "index.html";
    if (here === "plot.html") here = "map.html";
    if (here && here.indexOf(".") === -1) here += ".html";
    var head = document.getElementById("site-head");
    head.className = "site-head";
    head.innerHTML =
      '<a class="skip" href="#main">Skip to content</a><nav class="navbar navbar-expand-xl" aria-label="Main"><div class="wrap d-flex flex-wrap align-items-center justify-content-between">' +
      '<a class="brand" href="index.html">' + MARK + "Bharat Farms</a>" +
      '<button class="navbar-toggler" type="button" data-bs-toggle="collapse" data-bs-target="#nav" aria-controls="nav" aria-expanded="false" aria-label="Menu"><span class="navbar-toggler-icon"></span></button>' +
      '<div class="collapse navbar-collapse flex-grow-0" id="nav"><div class="navbar-nav">' +
      MAIN.concat(MORE).map(function (i) { return link(i, here); }).join("") + "</div></div></div></nav>";
    var foot = document.getElementById("site-foot");
    foot.className = "site-foot";
    foot.innerHTML =
      '<div class="wrap"><div class="row g-4"><div class="col-md-5"><span class="brand">Bharat Farms</span><p class="mt-2 mb-0">A project from CMRIT, Kundanahalli, Bengaluru, Karnataka 560067.</p></div>' +
      '<div class="col-6 col-md-3"><ul>' + MAIN.map(function (i) { return '<li><a href="' + i[0] + '">' + i[1] + "</a></li>"; }).join("") + "</ul></div>" +
      '<div class="col-6 col-md-3"><ul>' + MORE.map(function (i) { return '<li><a href="' + i[0] + '">' + i[1] + "</a></li>"; }).join("") + "</ul></div></div>" +
      '<p class="mt-4 mb-0" style="max-width:75ch">Prices come from Agmarknet through data.gov.in. Satellite pictures are Copernicus Sentinel-2. Weather is from OpenWeather and Open-Meteo. Use this as a guide, and check with your local Krishi Vigyan Kendra before big decisions.</p></div>';
  }

  document.addEventListener("DOMContentLoaded", function () {
    chrome();
    BF.mountVoiceWidget();
  });
})();
