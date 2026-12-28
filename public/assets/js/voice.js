// Speech in, speech out, and the floating assistant.
// Listening: OpenAI when the site has a key, else the browser's own recogniser.
// Reading aloud: always the device's own voices (free, no key).
(function () {
  var BF = (window.BF = window.BF || {});
  BF.LANGS = {
    en: "English", hi: "हिन्दी", bn: "বাংলা", te: "తెలుగు", mr: "मराठी", ta: "தமிழ்",
    gu: "ગુજરાતી", kn: "ಕನ್ನಡ", ml: "മലയാളം", pa: "ਪੰਜਾਬੀ", or: "ଓଡ଼ିଆ", as: "অসমীয়া", ur: "اردو",
  };

  BF.lang = function () {
    var saved = BF.store.get("lang");
    var device = (navigator.language || "en").slice(0, 2);
    return BF.LANGS[saved] ? saved : BF.LANGS[device] ? device : "en";
  };
  BF.fillLangs = function (sel) {
    sel.innerHTML = Object.keys(BF.LANGS).map(function (c) {
      return '<option value="' + c + '" lang="' + c + '">' + BF.LANGS[c] + "</option>";
    }).join("");
    sel.value = BF.lang();
    sel.addEventListener("change", function () { BF.store.set("lang", sel.value); });
  };

  // ---- reading aloud ----
  function voices() {
    return new Promise(function (done) {
      var v = speechSynthesis.getVoices();
      if (v.length) return done(v);
      var timer = setTimeout(function () { done(speechSynthesis.getVoices()); }, 1500);
      speechSynthesis.addEventListener("voiceschanged", function () {
        clearTimeout(timer);
        done(speechSynthesis.getVoices());
      }, { once: true });
    });
  }

  // quiet: say nothing if the device has no voice for the language.
  BF.speak = async function (text, lang, quiet) {
    if (!window.speechSynthesis) {
      if (!quiet) BF.toast("This browser cannot read text aloud.");
      return;
    }
    if (speechSynthesis.speaking) {
      speechSynthesis.cancel();
      if (!quiet) return; // pressing the button again stops it
    }
    var voice = (await voices()).filter(function (v) { return v.lang.toLowerCase().slice(0, 2) === lang; })[0];
    if (!voice) {
      if (!quiet) BF.toast("This device has no " + (BF.LANGS[lang] || lang) + " voice. You can add one in its text-to-speech settings.");
      return;
    }
    // Chrome stops long utterances part-way, so speak sentence by sentence.
    (text.match(/[^.!?।\n]+[.!?।\n]*/g) || [text]).forEach(function (part) {
      if (!part.trim()) return;
      var u = new SpeechSynthesisUtterance(part.trim());
      u.voice = voice;
      u.lang = voice.lang;
      speechSynthesis.speak(u);
    });
  };

  // ---- listening ----
  BF.transcribeFile = async function (blob, name, lang) {
    if (blob.size > 4.3 * 1024 * 1024) throw new Error("That recording is too large. Keep it under 4 MB.");
    var fd = new FormData();
    fd.append("file", blob, name);
    fd.append("language", lang);
    return (await BF.api.postForm("/api/voice/stt", fd)).text;
  };

  // Returns a toggle. on: {start(), stop(), text(t), error(message)}
  BF.listener = function (getLang, on) {
    var active = null;

    async function viaServer() {
      var stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      var rec = new MediaRecorder(stream);
      var chunks = [];
      rec.ondataavailable = function (e) { if (e.data.size) chunks.push(e.data); };
      rec.onstop = async function () {
        active = null;
        stream.getTracks().forEach(function (t) { t.stop(); });
        on.stop();
        var type = rec.mimeType || "audio/webm"; // iPhones record mp4
        var ext = /mp4/.test(type) ? "mp4" : /ogg/.test(type) ? "ogg" : "webm";
        try {
          var text = await BF.transcribeFile(new Blob(chunks, { type: type }), "speech." + ext, getLang());
          if (text) on.text(text);
          else on.error("No speech was heard. Move closer to the microphone and try again.");
        } catch (e) { on.error(e.message); }
      };
      active = rec;
      rec.start();
      on.start();
    }

    function viaBrowser() {
      var Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!Rec) { on.error("Voice typing is not available in this browser. Try Chrome, or type instead."); return; }
      var rec = new Rec(), text = "", failed = "";
      rec.lang = getLang() + "-IN";
      rec.continuous = true;
      rec.onresult = function (e) {
        text = Array.from(e.results).map(function (r) { return r[0].transcript; }).join(" ").trim();
      };
      rec.onerror = function (e) {
        failed = e.error === "not-allowed" ? "Allow microphone access in your browser, then try again."
          : e.error === "no-speech" ? "No speech was heard. Move closer to the microphone and try again."
          : "Voice typing did not work in this browser. Try Chrome, or type instead.";
      };
      rec.onend = function () {
        active = null;
        on.stop();
        if (text) on.text(text);
        else on.error(failed || "No speech was heard. Try again.");
      };
      active = rec;
      rec.start();
      on.start();
    }

    return async function toggle() {
      if (active) { active.stop(); return; }
      var s = await BF.status;
      try {
        if (s.openai && navigator.mediaDevices && window.MediaRecorder) await viaServer();
        else viaBrowser();
      } catch (e) {
        active = null;
        on.error("Allow microphone access in your browser, then try again.");
      }
    };
  };

  // ---- assistant ----
  BF.mountVoiceWidget = function () {
    var btn = document.createElement("button");
    btn.id = "bf-voice-btn";
    btn.type = "button";
    btn.textContent = "Ask a question";
    btn.setAttribute("aria-expanded", "false");
    btn.setAttribute("aria-controls", "bf-voice-panel");
    document.body.appendChild(btn);

    var panel = document.createElement("section");
    panel.id = "bf-voice-panel";
    panel.setAttribute("aria-label", "Ask a question");
    panel.innerHTML =
      '<div class="d-flex justify-content-between align-items-center gap-2"><h2 class="h5 m-0">Ask a question</h2>' +
      '<select id="bf-voice-lang" class="form-select form-select-sm w-auto" style="min-height:0" aria-label="Language"></select></div>' +
      '<div id="bf-voice-log" aria-live="polite"><div class="msg">Ask about your fields, prices, news or a farming problem, in your own language.</div></div>' +
      '<form id="bf-voice-form"><input id="bf-voice-input" class="form-control mb-2" maxlength="2000" autocomplete="off" aria-label="Your question" placeholder="Type your question">' +
      '<div class="d-flex gap-2"><button class="btn btn-success flex-fill">Ask</button><button type="button" id="bf-voice-mic" class="btn btn-outline-success flex-fill">Speak</button></div></form>';
    document.body.appendChild(panel);

    var logBox = document.getElementById("bf-voice-log");
    var input = document.getElementById("bf-voice-input");
    var lang = document.getElementById("bf-voice-lang");
    var mic = document.getElementById("bf-voice-mic");
    BF.fillLangs(lang);

    function say(text, who) {
      var d = document.createElement("div");
      d.className = "msg" + (who === "you" ? " you" : "");
      d.textContent = text;
      logBox.appendChild(d);
      logBox.scrollTop = logBox.scrollHeight;
      return d;
    }

    var askedPlace = false; // ask for the location once per page at most
    var talk = []; // recent turns, so follow-up questions make sense

    async function ask(text) {
      text = text.trim();
      if (!text) return;
      say(text, "you");
      input.value = "";
      var wait = say("Thinking…");
      try {
        var send = function (here) {
          return BF.api.post("/api/voice/assistant", {
            message: text, language: lang.value, plot_id: BF.currentPlotId || null, history: talk,
            lat: here ? here.lat : null, lon: here ? here.lon : null,
          });
        };
        var r = await send(await BF.hereNow());
        wait.textContent = r.reply;
        if (r.needs_location && !askedPlace) {
          askedPlace = true;
          var note = say("Allow your location to get the price at mandis near you.");
          try {
            var here = await BF.locate();
            note.textContent = "Checking the mandis near you…";
            r = await send(here);
            wait.textContent = r.reply;
            note.remove();
          } catch (e) {
            note.textContent = "That is the all-India price. For your local price, name your town in the question, for example “onion price near Nashik”.";
          }
        }
        talk = talk.concat({ who: "farmer", text: text }, { who: "assistant", text: r.reply.slice(0, 4000) }).slice(-6);
        BF.speak(r.reply, r.language, true);
      } catch (e) {
        wait.textContent = e.status === 503
          ? "The assistant is not switched on for this site yet. Prices, weather, news and field reports all work without it."
          : e.message;
      }
      logBox.scrollTop = logBox.scrollHeight;
    }

    btn.addEventListener("click", function () {
      var open = panel.classList.toggle("open");
      btn.textContent = open ? "Close" : "Ask a question";
      btn.setAttribute("aria-expanded", String(open));
      if (open) input.focus();
      else if (window.speechSynthesis) speechSynthesis.cancel();
    });
    document.getElementById("bf-voice-form").addEventListener("submit", function (e) {
      e.preventDefault();
      ask(input.value);
    });
    mic.addEventListener("click", BF.listener(function () { return lang.value; }, {
      start: function () { mic.classList.add("rec-on"); mic.textContent = "Stop"; },
      stop: function () { mic.classList.remove("rec-on"); mic.textContent = "Speak"; },
      text: ask,
      error: function (m) { say(m); },
    }));
  };
})();
