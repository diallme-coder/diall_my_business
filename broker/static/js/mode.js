/* Runs in <head> before the page paints, so dark mode never flashes white.
   Saved choice wins; otherwise follow the device setting. */
(function () {
  var mode = "light";
  try {
    mode = localStorage.getItem("portal-mode") ||
      (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  } catch (e) { /* storage blocked: stay light */ }
  document.documentElement.setAttribute("data-mode", mode === "dark" ? "dark" : "light");
})();
