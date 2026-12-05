/* Runs in <head> before the page paints, so dark mode and the collapsed menu never flash.
   Saved choices win; otherwise follow the device setting. */
(function () {
  var root = document.documentElement, mode = "light", side = "open";
  try {
    mode = localStorage.getItem("portal-mode") ||
      (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    side = localStorage.getItem("portal-side") || "open";
  } catch (e) { /* storage blocked: defaults */ }
  root.setAttribute("data-mode", mode === "dark" ? "dark" : "light");
  root.setAttribute("data-side", side === "collapsed" ? "collapsed" : "open");
})();
