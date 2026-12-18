/* Privacy gate: the only place third-party scripts may be loaded from.
 *
 * Runs before app.js on every page. Nothing optional is loaded unless:
 *   - the visitor allowed its category (server cookie, see broker/privacy.py), and
 *   - the browser is not sending Global Privacy Control (navigator.globalPrivacyControl), and
 *   - the page is not sensitive (sign-in, account, portals, booking): those pages never load third-party code,
 *     so no vendor can see form fields, search terms, health or immigration details, or keystrokes.
 * The Content-Security-Policy also blocks any host whose category is not allowed, as a second lock.
 */
(function () {
  "use strict";
  var cfg = document.getElementById("privacy-config");
  if (!cfg) return;
  var parse = function (attr, fallback) {
    try { return JSON.parse(cfg.getAttribute(attr) || ""); } catch (e) { return fallback; }
  };
  var allowed = (cfg.getAttribute("data-allowed") || "").split(",").filter(Boolean);
  var scripts = parse("data-scripts", []);
  var gpc = navigator.globalPrivacyControl === true;

  // 1. Global Privacy Control: an opt-out of sale, sharing and targeted advertising, applied before anything loads.
  if (gpc) {
    allowed = [];                                   // every optional category is a sale/share category today
    var status = document.querySelectorAll("[data-gpc-status]");
    for (var i = 0; i < status.length; i++) status[i].hidden = false;
    // The server did not see the Sec-GPC header (for example an extension that only sets the JS property):
    // record the opt-out there too, so server-side events and the account honor it.
    if (cfg.getAttribute("data-server-gpc") !== "1" && window.fetch) {
      var token = document.querySelector('meta[name="csrf-token"]');
      var body = new URLSearchParams();
      body.set("action", "gpc");
      body.set("csrf_token", token ? token.getAttribute("content") : "");
      fetch(cfg.getAttribute("data-choices-url"), {
        method: "POST", credentials: "same-origin", body: body,
        headers: { "X-CSRF-Token": token ? token.getAttribute("content") : "" }
      }).catch(function () { /* the browser still blocks everything below */ });
    }
  }

  // 2. Opted out, or category off: delete what those vendors stored, right away.
  var expire = function (name) {
    var host = location.hostname, parts = host.split(".");
    var domains = [""];
    for (var j = 0; j < parts.length - 1; j++) domains.push("; domain=." + parts.slice(j).join("."));
    domains.forEach(function (d) {
      document.cookie = name + "=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/" + d;
    });
  };
  parse("data-clear-cookies", []).forEach(expire);
  parse("data-clear-storage", []).forEach(function (key) {
    try { localStorage.removeItem(key); sessionStorage.removeItem(key); } catch (e) { /* storage blocked */ }
  });

  // 3. Load only what is allowed (the server already left out sensitive pages and disallowed categories).
  if (cfg.getAttribute("data-sensitive") === "1") return;
  scripts.forEach(function (s) {
    if (allowed.indexOf(s.category) === -1 || !/^https:\/\//.test(s.src || "")) return;
    if (gpc) return;
    var el = document.createElement("script");
    el.src = s.src; el.async = true;
    el.setAttribute("data-category", s.category);
    document.head.appendChild(el);
  });

  // 4. Keep the banner from covering focused elements (2.4.11): pad the page by its height.
  var banner = document.querySelector("[data-privacy-banner]");
  if (banner) {
    var pad = function () { document.documentElement.style.setProperty("--banner-h", banner.offsetHeight + "px");
      document.body.style.paddingBottom = banner.offsetHeight + "px"; };
    if (gpc) { banner.hidden = true; } else { pad(); window.addEventListener("resize", pad); }
  }
})();
