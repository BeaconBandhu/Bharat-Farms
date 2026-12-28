// Village search + "use my location", shared by the weather and map pages.
(function () {
  BF.placeFinder = function (onPick) {
    var form = document.getElementById("find"), input = document.getElementById("place");
    var list = document.getElementById("places"), here = document.getElementById("here");
    form.addEventListener("submit", async function (e) {
      e.preventDefault();
      if (input.value.trim().length < 2) { input.focus(); return; }
      BF.busy(list, "Searching");
      try {
        var found = (await BF.api.get("/api/weather/places?q=" + encodeURIComponent(input.value.trim()))).places;
        list.innerHTML = found.length ? "" : "<li class='muted'>No place found with that name. Check the spelling or try the nearest town.</li>";
        found.forEach(function (p) {
          var b = document.createElement("button");
          b.type = "button";
          b.innerHTML = "<strong>" + BF.esc(p.name) + '</strong> <span class="muted">' + BF.esc(p.region) + "</span>";
          b.addEventListener("click", function () { list.innerHTML = ""; input.value = p.name; onPick(p.lat, p.lon, p.name); });
          var li = document.createElement("li");
          li.appendChild(b);
          list.appendChild(li);
        });
      } catch (err) { BF.fail(list, err.message); }
    });
    here.addEventListener("click", function () {
      if (!navigator.geolocation) { BF.toast("This device cannot share its location. Search for your village instead."); return; }
      here.disabled = true;
      navigator.geolocation.getCurrentPosition(function (p) {
        here.disabled = false;
        list.innerHTML = "";
        onPick(p.coords.latitude, p.coords.longitude, "");
      }, function () {
        here.disabled = false;
        BF.toast("Location is blocked. Allow it in your browser, or search for your village.");
      }, { timeout: 15000 });
    });
  };
})();
