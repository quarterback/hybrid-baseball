/* One group on screen at a time, with a list of groups beside it.
   A page with many stacked groups calls siGroups() instead of scrolling.
   Every group stays in the page, so forms still submit all their fields.
   The open group is kept in the address as ?group=. */
function siGroups(opt) {
  var groups = [];
  if (opt.heads) {
    var heads = Array.prototype.filter.call(document.querySelectorAll(opt.heads), function (h) {
      return h.parentElement === document.querySelector(opt.within || '.si-main');
    });
    heads.forEach(function (h, i) {
      var nodes = [h], n = h.nextElementSibling;
      while (n && n !== heads[i + 1] && n.tagName !== 'SCRIPT') { nodes.push(n); n = n.nextElementSibling; }
      groups.push({ label: h.textContent.trim(), nodes: nodes });
    });
  } else {
    document.querySelectorAll(opt.blocks).forEach(function (b) {
      var t = b.querySelector(opt.title);
      var label = ''; if (t) { var c = t.cloneNode(true); c.querySelectorAll('.si-m, .sub, small').forEach(function (x) { x.remove(); }); label = c.textContent.trim(); }
      groups.push({ label: label, nodes: [b] });
    });
  }
  if (groups.length < 2) return;
  var slug = function (s) { return s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, ''); };
  var wrap = document.createElement('div'); wrap.className = 'si-grid';
  var nav = document.createElement('nav'); nav.className = 'si-c2 si-side'; nav.setAttribute('aria-label', opt.label || 'Groups');
  var body = document.createElement('div'); body.className = 'si-c10';
  var first = groups[0].nodes[0];
  first.parentNode.insertBefore(wrap, first);
  wrap.appendChild(nav); wrap.appendChild(body);
  var lastSection = null;
  groups.forEach(function (g) {
    var parts = g.label.split(' · '), section = parts.length > 1 ? parts[0] : '', name = parts.length > 1 ? parts.slice(1).join(' · ') : g.label;
    g.id = slug(g.label);
    g.el = document.createElement('div'); g.el.hidden = true;
    g.nodes.forEach(function (n) { g.el.appendChild(n); });
    body.appendChild(g.el);
    if (section && section !== lastSection) {
      var s = document.createElement('span'); s.className = 'si-side-h'; s.textContent = section; nav.appendChild(s); lastSection = section;
    }
    g.link = document.createElement('a'); g.link.href = '?group=' + g.id; g.link.textContent = name;
    g.link.addEventListener('click', function (e) { e.preventDefault(); show(g.id, true); });
    nav.appendChild(g.link);
  });
  function show(id, write) {
    var found = groups.some(function (g) { return g.id === id; });
    if (!found) id = groups[0].id;
    groups.forEach(function (g) {
      var on = g.id === id; g.el.hidden = !on; g.link.classList.toggle('on', on);
      if (on) g.link.setAttribute('aria-current', 'true'); else g.link.removeAttribute('aria-current');
    });
    if (write) { var u = new URL(location.href); u.searchParams.set('group', id); history.replaceState(null, '', u); }
    window.dispatchEvent(new Event('resize'));
  }
  show(new URL(location.href).searchParams.get('group') || groups[0].id, false);
}
