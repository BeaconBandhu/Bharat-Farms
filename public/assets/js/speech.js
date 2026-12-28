(function () {
  var $ = function (x) { return document.getElementById(x); };
  var mic = $("mic"), msg = $("msg");
  BF.fillLangs($("lang"));
  function lang() { return $("lang").value; }
  function put(t) { msg.innerHTML = ""; $("text").value = ($("text").value + " " + t).trim(); }

  BF.status.then(function (s) {
    $("upload").hidden = !s.openai;
    $("how").textContent = s.openai
      ? "Your recording is sent to OpenAI to be written out. We do not keep it."
      : "This uses your browser's own voice typing, which works best in Chrome.";
  });
  mic.addEventListener("click", BF.listener(lang, {
    start: function () { msg.innerHTML = ""; mic.classList.add("rec-on"); mic.textContent = "Stop recording"; },
    stop: function () { mic.classList.remove("rec-on"); mic.textContent = "Start recording"; BF.busy(msg, "Writing out your words"); },
    text: put,
    error: function (m) { BF.fail(msg, m); },
  }));
  $("audio").addEventListener("change", async function () {
    if (!this.files[0]) return;
    BF.busy(msg, "Writing out your words");
    try { put((await BF.transcribeFile(this.files[0], this.files[0].name, lang())) || ""); }
    catch (e) { BF.fail(msg, e.message); }
  });
  $("copy").addEventListener("click", async function () {
    if (!$("text").value) return;
    try { await navigator.clipboard.writeText($("text").value); BF.toast("Text copied"); }
    catch (e) { $("text").select(); BF.toast("Press Ctrl+C to copy the selected text."); }
  });
  $("speak").addEventListener("click", function () { if ($("text").value) BF.speak($("text").value, lang()); });
})();
