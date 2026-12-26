// Runs before anything is drawn, so that a page never flashes in the other theme. The rest is in src/theme.tsx.
// Browsers keep this file for a year: after a change, raise the number behind its name in index.html.
(function () {
  var picked;
  try { picked = localStorage.getItem("theme"); } catch (e) { /* storage is off: follow the device */ }
  document.documentElement.dataset.theme = picked === "light" || picked === "dark" ? picked
    : matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
})();
