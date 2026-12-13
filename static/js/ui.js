/* Shared page behaviour. No inline scripts or onclick attributes are used anywhere, so the browser can be told
   to run only scripts that come from this site (Content-Security-Policy).
   Buttons use data-action="...", selects use data-submit-on-change or data-goto-on-change. */
(function () {
  function toggleSidebar() {
    var sidebar = document.getElementById('sidebar');
    var overlay = document.getElementById('sidebarOverlay');
    if (!sidebar || !overlay) return;
    sidebar.classList.toggle('open');
    overlay.classList.toggle('show');
    document.body.style.overflow = sidebar.classList.contains('open') ? 'hidden' : '';
  }

  function toggleTheme() {
    var next = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', next);
    try { localStorage.setItem('lw-theme', next); } catch (e) {}
    document.dispatchEvent(new CustomEvent('themechange', { detail: next }));
  }

  function dismissAlert(el) {
    if (!el) return;
    el.classList.add('fade-out');
    el.addEventListener('animationend', function () { el.remove(); });
    setTimeout(function () { if (el.parentNode) el.remove(); }, 600);
  }

  function toggleExpenseMenu(trigger) {
    var sub = document.getElementById('expense-submenu');
    var arrow = document.getElementById('expense-arrow');
    if (!sub) return;
    var open = sub.classList.toggle('open');
    if (arrow) arrow.classList.toggle('open', open);
    if (trigger) trigger.setAttribute('aria-expanded', open);
  }

  var actions = {
    'toggle-sidebar': toggleSidebar,
    'toggle-theme': toggleTheme,
    'dismiss-alert': function (el) { dismissAlert(el.closest('.alert')); },
    'toggle-expense-menu': function (el, e) { e.preventDefault(); toggleExpenseMenu(el); },
    'print': function () { window.print(); },
    'back': function (el, e) { e.preventDefault(); window.history.back(); }
  };

  document.addEventListener('click', function (e) {
    var trigger = e.target.closest('[data-action]');
    if (trigger && actions[trigger.dataset.action]) {
      actions[trigger.dataset.action](trigger, e);
      return;
    }
    /* A table row with data-href opens that page when clicked (links and buttons inside keep working). */
    var row = e.target.closest('tr[data-href]');
    if (!row || e.target.closest('a, button, input, select, textarea, label')) return;
    if (window.getSelection && String(window.getSelection())) return;
    if (e.metaKey || e.ctrlKey) { window.open(row.dataset.href, '_blank'); return; }
    window.location.href = row.dataset.href;
  });

  document.addEventListener('keydown', function (e) {
    var row = e.target.closest && e.target.closest('tr[data-href]');
    if (row && e.target === row && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      window.location.href = row.dataset.href;
    }
  });

  document.addEventListener('change', function (e) {
    var el = e.target;
    /* Choosing a ready-made period clears the typed month / year / dates, which would otherwise win over it. */
    if (el.hasAttribute && el.hasAttribute('data-clear-fields') && el.form) {
      el.form.querySelectorAll(el.dataset.clearFields).forEach(function (f) { f.value = ''; });
    }
    if (el.hasAttribute && el.hasAttribute('data-submit-on-change') && el.form) el.form.submit();
    else if (el.hasAttribute && el.hasAttribute('data-goto-on-change') && el.value) window.location.href = el.value;
  });

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('.alert[data-auto-dismiss]').forEach(function (alert) {
      var delay = parseInt(alert.dataset.autoDismiss, 10) || 4000;
      setTimeout(function () { dismissAlert(alert); }, delay);
    });
  });
})();
