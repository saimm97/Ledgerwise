/* Runs in the page head, before first paint, so the saved theme shows with no flash. Light is the default. */
(function () {
  var t = 'light';
  try { t = localStorage.getItem('lw-theme') || 'light'; } catch (e) {}
  document.documentElement.setAttribute('data-theme', t);
})();
