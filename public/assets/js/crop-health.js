(function () {
  var $ = function (x) { return document.getElementById(x); };
  var photo = null, out = $("out");
  BF.fillLangs($("lang"));
  BF.needsAI($("ai-note"), "Plant check is not switched on for this site yet. The site owner needs to add an OpenAI or Kindwise key.", "plant_check");

  // Phone photos are often over the 4.5 MB upload limit, so shrink them first.
  function shrink(file) {
    return new Promise(function (done, fail) {
      var img = new Image(), url = URL.createObjectURL(file);
      img.onload = function () {
        var k = Math.min(1, 1600 / Math.max(img.width, img.height));
        var c = document.createElement("canvas");
        c.width = Math.round(img.width * k);
        c.height = Math.round(img.height * k);
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        URL.revokeObjectURL(url);
        c.toBlob(done, "image/jpeg", 0.86);
      };
      img.onerror = function () { URL.revokeObjectURL(url); fail(new Error("That file could not be opened as a photo. Choose a JPG or PNG.")); };
      img.src = url;
    });
  }

  $("file").addEventListener("change", async function () {
    photo = null;
    $("preview").hidden = true;
    if (!this.files[0]) return;
    try {
      photo = await shrink(this.files[0]);
      $("preview").src = URL.createObjectURL(photo);
      $("preview").hidden = false;
    } catch (e) { BF.fail(out, e.message); }
  });

  $("form").addEventListener("submit", async function (e) {
    e.preventDefault();
    if (!photo) { BF.fail(out, "Choose a photo first."); return; }
    var lang = $("lang").value, fd = new FormData();
    fd.append("file", photo, "plant.jpg");
    fd.append("language", lang);
    fd.append("crop", $("crop").value);
    $("go").disabled = true;
    BF.busy(out, "Looking at your photo. This takes about 20 seconds.");
    try {
      var r = await BF.api.postForm("/api/health/diagnose", fd);
      out.innerHTML = '<h2>What we found</h2><div id="answer" style="white-space:pre-wrap;max-width:70ch"></div>' + (r.checked_by ? '<p class="muted mt-3 mb-0">Problem identified by ' + BF.esc(r.checked_by) + " crop.health</p>" : "") + '<button id="speak" class="btn btn-outline-success mt-3">Read aloud</button>';
      $("answer").textContent = r.diagnosis;
      $("answer").lang = r.language;
      $("speak").addEventListener("click", function () { BF.speak(r.diagnosis, r.language); });
    } catch (err) {
      BF.fail(out, err.status === 503 ? "Plant check is not switched on for this site yet." : err.message);
    }
    $("go").disabled = false;
  });
})();
