/* Draws every chart described in <script id="chart-data" type="application/json">.
   Colours come from the theme's CSS variables, and charts redraw when the theme changes.
   Each spec: {id, type: "bar"|"line"|"doughnut", labels, datasets: [{label, data, color?, type?, fill?, dash?}],
               money: bool, stacked: bool, unit: "h"} */
(function () {
  var node = document.getElementById('chart-data');
  if (!node || typeof Chart === 'undefined') return;
  var specs = JSON.parse(node.textContent || '[]');
  var live = [];

  function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
  var FALLBACK = ['#059669', '#1d4ed8', '#0e9fae', '#d97706', '#7c3aed', '#64748b'];
  function palette() { return [1, 2, 3, 4, 5, 6].map(function (i) { return css('--chart-' + i) || FALLBACK[i - 1]; }); }
  function fmt(v, spec) {
    var n = Number(v) || 0;
    var s = Math.abs(n) >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : Math.abs(n) >= 1e4 ? (n / 1e3).toFixed(0) + 'k' : n.toLocaleString(undefined, { maximumFractionDigits: 1 });
    return spec.unit ? s + ' ' + spec.unit : s;
  }

  function draw() {
    live.forEach(function (c) { c.destroy(); });
    live = [];
    var colors = palette(), text = css('--text-muted'), grid = css('--border-light'), surface = css('--surface');
    Chart.defaults.font.family = "Inter, system-ui, sans-serif";
    Chart.defaults.font.size = 12;
    Chart.defaults.color = text;
    specs.forEach(function (spec) {
      var el = document.getElementById(spec.id);
      if (!el) return;
      var doughnut = spec.type === 'doughnut';
      var datasets = spec.datasets.map(function (d, i) {
        var color = (d.color && (css(d.color) || (d.color.charAt(0) === '#' ? d.color : ''))) || colors[i % colors.length];
        if (doughnut) return { data: d.data, backgroundColor: colors, borderColor: surface, borderWidth: 3, hoverOffset: 6 };
        var line = (d.type || spec.type) === 'line';
        return {
          label: d.label, data: d.data, type: d.type, borderColor: color,
          backgroundColor: line ? color + '22' : color, borderWidth: line ? 2.5 : 0,
          borderRadius: line ? 0 : 6, borderSkipped: false, tension: .35, fill: !!d.fill,
          borderDash: d.dash ? [6, 5] : [], pointRadius: line && !d.dash ? 3 : 0, pointHoverRadius: 5,
          maxBarThickness: 34
        };
      });
      var scales = doughnut ? {} : {
        x: { stacked: !!spec.stacked, grid: { display: false }, border: { display: false } },
        y: { stacked: !!spec.stacked, beginAtZero: true, border: { display: false }, grid: { color: grid },
             ticks: { callback: function (v) { return fmt(v, spec); }, maxTicksLimit: 5 } }
      };
      live.push(new Chart(el.getContext('2d'), {
        type: spec.type, data: { labels: spec.labels, datasets: datasets },
        options: {
          responsive: true, maintainAspectRatio: false, cutout: doughnut ? '68%' : undefined,
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: { display: datasets.length > 1 || doughnut, position: doughnut ? 'right' : 'bottom',
                      labels: { usePointStyle: true, boxWidth: 8, boxHeight: 8, padding: 16 } },
            tooltip: { backgroundColor: css('--text'), titleColor: surface, bodyColor: surface, padding: 10, cornerRadius: 8,
                       callbacks: { label: function (ctx) { var v = doughnut ? ctx.parsed : ctx.parsed.y;
                         return ' ' + (ctx.dataset.label ? ctx.dataset.label + ': ' : ctx.label + ': ') + fmt(v, spec); } } }
          },
          scales: scales
        }
      }));
    });
  }
  draw();
  document.addEventListener('themechange', draw);
})();
