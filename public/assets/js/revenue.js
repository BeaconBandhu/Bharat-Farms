// Income estimate. Each crop has its own land, yield, price and cost.
(function () {
  var $ = function (x) { return document.getElementById(x); };
  var PER_ACRE = 2.47105;
  // Rough national average yields, quintals per hectare.
  var YIELD = { Wheat: 35, Paddy: 42, Maize: 35, Cotton: 14, Soybean: 11, Sugarcane: 800, Onion: 170, Potato: 240, Tomato: 250, Mustard: 14, Gram: 12, Groundnut: 20, Tur: 9, Bajra: 15, Jowar: 11 };
  var rows = [];
  $("crop").innerHTML = Object.keys(YIELD).map(function (c) { return "<option>" + c + "</option>"; }).join("");
  BF.fillStates($("state"), "All India");
  var money = function (n) { return (n < 0 ? "-₹" : "₹") + Math.abs(Math.round(n)).toLocaleString("en-IN"); };

  function total() {
    var sales = 0, costs = 0;
    rows.forEach(function (r) { sales += r.acres * r.yield * r.price; costs += r.acres * r.cost; });
    $("sales").textContent = money(sales);
    $("costs").textContent = money(costs);
    $("profit").textContent = money(sales - costs);
  }
  function field(r, key, label, step) {
    var id = key + "-" + r.id;
    return '<div class="col-6 col-lg-2"><label class="form-label" for="' + id + '">' + label + '</label><input id="' + id + '" data-key="' + key + '" type="number" min="0" step="' + step + '" class="form-control" value="' + (r[key] || "") + '"></div>';
  }
  function draw() {
    var box = $("rows");
    if (!rows.length) { box.innerHTML = '<p class="empty">Add your first crop to see an estimate.</p>'; total(); return; }
    box.innerHTML = '<ul class="rows"></ul>';
    rows.forEach(function (r) {
      var li = document.createElement("li");
      li.innerHTML = '<div class="row g-3 align-items-end"><div class="col-12 col-lg-3"><strong class="fs-5">' + r.crop + '</strong><br><span class="muted">' + BF.esc(r.note) + "</span></div>" +
        field(r, "acres", "Land, acres", "0.1") + field(r, "yield", "Quintals an acre", "0.1") + field(r, "price", "₹ a quintal", "1") + field(r, "cost", "Cost, ₹ an acre", "100") +
        '<div class="col-12 col-lg-1"><button type="button" class="btn btn-link p-0">Remove</button></div></div>';
      li.querySelectorAll("input").forEach(function (i) { i.addEventListener("input", function () { r[i.dataset.key] = Math.max(parseFloat(i.value) || 0, 0); total(); }); });
      li.querySelector("button").addEventListener("click", function () { rows.splice(rows.indexOf(r), 1); draw(); });
      box.firstChild.appendChild(li);
    });
    total();
  }
  $("add").addEventListener("submit", async function (e) {
    e.preventDefault();
    var crop = $("crop").value, state = $("state").value;
    var r = { id: Date.now(), crop: crop, acres: 1, yield: +(YIELD[crop] / PER_ACRE).toFixed(1), price: 0, cost: 0, note: "Getting today's mandi price" };
    rows.push(r);
    draw();
    try {
      var q = await BF.api.get("/api/prices?commodity=" + encodeURIComponent(crop) + (state ? "&state=" + encodeURIComponent(state) : ""));
      if (!q.available) throw 0;
      if (!r.price) r.price = Math.round(q.modal_price); // keep a price typed while waiting
      r.note = "Mandi price on " + BF.fmt.day(q.arrival_date) + ", " + (state || "all India");
    } catch (err) { r.note = "No recent mandi price. Enter the price you expect."; }
    if (rows.indexOf(r) >= 0) draw();
  });
  draw();
})();
