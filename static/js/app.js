(function () {
  var btns = document.querySelectorAll('[data-tab]');
  function show(id) {
    document.querySelectorAll('.tab-pane').forEach(function (p) { p.classList.toggle('on', p.id === id); });
    btns.forEach(function (b) { b.classList.toggle('active', b.dataset.tab === id); });
    if (window.initMaps) initMaps(document.getElementById(id));
  }
  if (btns.length) {
    btns.forEach(function (b) { b.addEventListener('click', function () { show(b.dataset.tab); history.replaceState(null, '', '#' + b.dataset.tab); }); });
    var h = location.hash.slice(1);
    show(document.getElementById(h) ? h : btns[0].dataset.tab);
  }
  function filterTable(sel) {                                         // Super Admin: search + role filter
    var q = document.querySelector('[data-filter="' + sel + '"]'), r = document.querySelector('[data-role-filter="' + sel + '"]');
    var text = q ? q.value.toLowerCase() : '', role = r ? r.value : '';
    document.querySelectorAll(sel + ' tbody tr[data-role]').forEach(function (tr) {
      tr.style.display = (!role || tr.dataset.role === role) && tr.textContent.toLowerCase().indexOf(text) > -1 ? '' : 'none';
    });
  }
  document.querySelectorAll('[data-filter],[data-role-filter]').forEach(function (el) {
    var sel = el.dataset.filter || el.dataset.roleFilter;
    el.addEventListener(el.tagName === 'SELECT' ? 'change' : 'input', function () { filterTable(sel); });
  });
  document.querySelectorAll('form[data-confirm]').forEach(function (f) {
    f.addEventListener('submit', function (e) { if (!confirm(f.dataset.confirm)) e.preventDefault(); });
  });
  document.querySelectorAll('.vbtn').forEach(function (b) {          // Captain updates: Voyage 1, Voyage 2 ...
    b.addEventListener('click', function () {
      document.querySelectorAll('.vdetail').forEach(function (d) { d.classList.toggle('on', d.id === b.dataset.target); });
      document.getElementById('vlist').style.display = 'none';        // show only the chosen voyage
      window.scrollTo(0, 0);
      if (window.initMaps) initMaps(document.getElementById(b.dataset.target));
    });
  });
  document.querySelectorAll('.vback').forEach(function (b) {          // back to the Voyage 1, Voyage 2 ... list
    b.addEventListener('click', function () {
      document.querySelectorAll('.vdetail').forEach(function (d) { d.classList.remove('on'); });
      document.getElementById('vlist').style.display = '';
      window.scrollTo(0, 0);
    });
  });
  var vb = document.getElementById('vbooking'), vs = document.getElementById('vship');
  if (vb && vs) vb.addEventListener('change', function () {           // pre-select the ship the customer chose
    var o = vb.options[vb.selectedIndex];
    if (o && o.dataset.ship) vs.value = o.dataset.ship;
  });
  var wake = null, timers = {};
  function sendLive(box) {
    var msg = box.parentNode.querySelector('.share-msg');
    navigator.geolocation.getCurrentPosition(function (p) {
      var fd = new FormData();
      fd.append('latitude', p.coords.latitude.toFixed(6));
      fd.append('longitude', p.coords.longitude.toFixed(6));
      fetch(box.dataset.url, { method: 'POST', body: fd, credentials: 'same-origin' })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          msg.textContent = d.ok ? 'Last sent ' + new Date().toLocaleTimeString() : (d.error || 'Not sent');
          if (!d.ok && d.stop) stopLive(box);
        })
        .catch(function () { msg.textContent = 'Could not send. Will retry in a minute.'; });
    }, function () {
      msg.textContent = 'Location blocked. Allow location access in the browser.';
    }, { enableHighAccuracy: true, timeout: 20000, maximumAge: 10000 });
  }
  function getWake() {
    if (navigator.wakeLock) navigator.wakeLock.request('screen').then(function (w) { wake = w; }).catch(function () {});
  }
  function startLive(box) {
    if (!navigator.geolocation) {
      box.checked = false;
      box.parentNode.querySelector('.share-msg').textContent = 'This browser does not support location.';
      return;
    }
    sendLive(box);
    timers[box.id] = setInterval(function () { sendLive(box); }, 60000);
    try { localStorage.setItem(box.id, '1'); } catch (e) {}
    getWake();
  }
  function stopLive(box) {
    clearInterval(timers[box.id]);
    box.checked = false;
    try { localStorage.removeItem(box.id); } catch (e) {}
    if (wake) { wake.release(); wake = null; }
  }
  document.querySelectorAll('.auto-share').forEach(function (box) {
    box.addEventListener('change', function () { if (box.checked) startLive(box); else stopLive(box); });
    var on = false;
    try { on = localStorage.getItem(box.id) === '1'; } catch (e) {}
    if (on) { box.checked = true; startLive(box); }
  });
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden && !wake && document.querySelector('.auto-share:checked')) getWake();
  });
  document.querySelectorAll('.btn-geo').forEach(function (b) {
    b.addEventListener('click', function () {
      var f = b.closest('form'), msg = f.querySelector('.geo-msg');
      if (!navigator.geolocation) { msg.textContent = 'This browser does not support location.'; return; }
      msg.textContent = 'Getting your location...';
      navigator.geolocation.getCurrentPosition(function (p) {
        f.elements.latitude.value = p.coords.latitude.toFixed(6);
        f.elements.longitude.value = p.coords.longitude.toFixed(6);
        msg.textContent = 'Location filled (accuracy about ' + Math.round(p.coords.accuracy) + ' m).';
      }, function () {
        msg.textContent = 'Could not get location. Allow location access in the browser, or type it manually.';
      }, { enableHighAccuracy: true, timeout: 15000 });
    });
  });
})();

(function () {                                   // mobile hamburger + side menu
  var burger = document.getElementById('burger');
  if (!burger) return;
  var tabs = document.querySelector('ul.tabs'), mq = window.matchMedia('(max-width: 767px)');
  var mark = document.createComment('tabs');
  if (tabs) tabs.parentNode.insertBefore(mark, tabs);
  function open(on) { document.body.classList.toggle('menu-open', on); burger.setAttribute('aria-expanded', on); }
  function place() {
    open(false);
    if (!tabs) return;
    if (mq.matches) document.getElementById('drawer-tabs').appendChild(tabs);
    else mark.parentNode.insertBefore(tabs, mark.nextSibling);
    document.getElementById('drawer-links').hidden = true;
  }
  burger.addEventListener('click', function () { open(!document.body.classList.contains('menu-open')); });
  document.getElementById('shade').addEventListener('click', function () { open(false); });
  document.getElementById('drawer').addEventListener('click', function (e) {
    if (e.target.closest('a, .nav-link')) { open(false); window.scrollTo(0, 0); }
  });
  mq.addEventListener('change', place);
  place();
})();
