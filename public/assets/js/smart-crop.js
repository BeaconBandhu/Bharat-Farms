(function () {
  var $ = function (x) { return document.getElementById(x); };
  BF.fillStates($("state"), "Choose your state");
  var m = new Date().getMonth(); // start on the season being sown now
  $("season").value = m >= 5 && m <= 8 ? "Kharif" : m >= 2 && m <= 4 ? "Zaid" : "Rabi";
  $("form").addEventListener("submit", async function (e) {
    e.preventDefault();
    var out = $("out");
    if (!$("state").value) { BF.fail(out, "Choose your state first."); return; }
    $("go").disabled = true;
    BF.busy(out, "Finding crops that suit your land");
    try {
      var r = await BF.api.post("/api/recommend", {
        location: $("state").value, state: $("state").value, soil_type: $("soil").value, season: $("season").value,
        rainfall_mm: parseFloat($("rain").value) || null, land_size_ha: (parseFloat($("land").value) || 0) / 2.47105 || null,
        budget_inr: parseFloat($("budget").value) || null, language: BF.lang(),
      });
      out.innerHTML = "<h2>Crops that suit your land</h2><ul class='rows'>" + r.crops.map(function (c) {
        return "<li><strong class='fs-5'>" + BF.esc(c.crop) + "</strong> " + (c.water_need ? '<span class="tag">Water need: ' + BF.esc(c.water_need) + "</span> " : "") +
          (c.est_input_cost_per_acre ? '<span class="tag warn">About ' + BF.esc(c.est_input_cost_per_acre) + " an acre</span>" : "") + "<br>" + BF.esc(c.why) + "</li>";
      }).join("") + "</ul><p class='small-note mt-3'>" + BF.esc(r.notes) + "</p>";
    } catch (err) { BF.fail(out, err.message); }
    $("go").disabled = false;
  });
})();
