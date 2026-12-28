(function () {
  var out = document.getElementById("out");
  function show(lat, lon, name) {
    BF.store.set("place", { lat: lat, lon: lon, name: name });
    BF.showWeather(out, lat, lon, name);
  }
  BF.placeFinder(show);
  var last = BF.store.get("place");
  if (last) show(last.lat, last.lon, last.name);
})();
