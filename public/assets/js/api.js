// Tiny fetch wrapper: same-origin API, injects the device id, unwraps errors.
(function () {
  var BF = (window.BF = window.BF || {});

  async function req(method, path, opts) {
    opts = opts || {};
    var headers = { "X-Device-Id": BF.deviceId || "anon" };
    for (var k in opts.headers || {}) headers[k] = opts.headers[k];

    var init = { method: method, headers: headers };
    if (opts.json !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.json);
    } else if (opts.form !== undefined) {
      init.body = opts.form; // FormData - let the browser set the boundary
    }

    var res;
    try {
      res = await fetch(path, init);
    } catch (e) {
      throw new Error("No connection. Check your internet and try again.");
    }
    var ct = res.headers.get("content-type") || "";
    var body;
    if (ct.indexOf("application/json") !== -1) body = await res.json().catch(function () { return null; });
    else if (ct.indexOf("audio/") === 0) body = await res.blob();
    else body = await res.text().catch(function () { return null; });

    if (!res.ok) {
      var msg =
        body && typeof body.detail === "string"
          ? body.detail
          : res.status === 413
            ? "That file is too large. Choose one under 4 MB."
            : res.status === 422
              ? "Some details are missing or not valid. Check them and try again."
              : "Something went wrong on our side. Try again in a minute.";
      var err = new Error(msg);
      err.status = res.status;
      err.body = body;
      throw err;
    }
    return body;
  }

  BF.api = {
    get: function (p) { return req("GET", p); },
    post: function (p, json) { return req("POST", p, { json: json }); },
    del: function (p) { return req("DELETE", p); },
    postForm: function (p, form) { return req("POST", p, { form: form }); },
    raw: req,
  };

  // Formatting helpers.
  BF.fmt = {
    inr: function (n) {
      if (n === null || n === undefined || isNaN(n)) return "—";
      return "₹" + Number(n).toLocaleString("en-IN");
    },
    pct: function (n) {
      if (n === null || n === undefined || isNaN(n)) return "—";
      return (n > 0 ? "+" : "") + Number(n).toFixed(1) + "%";
    },
    day: function (iso) {
      if (!iso) return "";
      return new Date(iso.length === 10 ? iso + "T00:00:00" : iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
    },
    area: function (ha) { return (ha * 2.47105).toFixed(1) + " acres (" + ha.toFixed(2) + " ha)"; },
    dir: function (n) {
      if (n === null || n === undefined || isNaN(n)) return "flat";
      return n > 0.5 ? "up" : n < -0.5 ? "down" : "flat";
    },
    arrow: function (n) {
      var d = BF.fmt.dir(n);
      return d === "up" ? "▲" : d === "down" ? "▼" : "▬";
    },
  };

  BF.toast = function (message) {
    var el = document.createElement("div");
    el.className = "toast-bf";
    el.setAttribute("role", "status");
    el.textContent = message;
    document.body.appendChild(el);
    setTimeout(function () { el.remove(); }, 5000);
  };
})();
