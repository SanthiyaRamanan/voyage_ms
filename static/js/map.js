function drawMap(el, pts) {
  var map = el._map, grp = el._grp;
  grp.clearLayers();
  var ll = pts.map(function (p) { return [p.lat, p.lng]; });
  if (ll.length > 1) L.polyline(ll, { color: '#0047ab', weight: 3 }).addTo(grp);
  pts.forEach(function (p, i) {
    var isLast = i === pts.length - 1;
    L.circleMarker([p.lat, p.lng], { radius: isLast ? 9 : (p.live ? 3 : 5), color: isLast ? '#002366' : '#0047ab',
      fillColor: isLast ? '#1e90ff' : '#73c2fb', fillOpacity: 0.9 })
      .addTo(grp).bindPopup('<b>' + p.status + '</b><br>' + p.time);
  });
  if (!pts.length) return;
  var latest = ll[ll.length - 1], link = el.nextElementSibling;
  if (link && link.classList.contains('gmap-link')) {
    link.href = 'https://www.google.com/maps?q=' + latest[0] + ',' + latest[1];
    link.hidden = false;
  }
  if (!el._fitted) { map.fitBounds(ll, { padding: [30, 30], maxZoom: 10 }); el._fitted = true; }
  else if (!map.getBounds().contains(latest)) { map.panTo(latest); }
}

function initMaps(root) {
  if (!window.L) return;
  (root || document).querySelectorAll('.voyage-map:not(.ready)').forEach(function (el) {
    if (!el.offsetParent) return;                       // hidden tab: start it when the tab opens
    el.classList.add('ready');
    el._map = L.map(el).setView([20, 78], 3);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',
      { maxZoom: 18, attribution: '&copy; OpenStreetMap contributors' }).addTo(el._map);
    el._grp = L.layerGroup().addTo(el._map);
    drawMap(el, JSON.parse(el.dataset.points || '[]'));
  });
}

function refreshMaps() {                                // live voyages: reload points every 30 s
  if (document.hidden) return;
  document.querySelectorAll('.voyage-map.ready[data-live="1"]').forEach(function (el) {
    if (!el.offsetParent) return;
    fetch('/api/voyages/' + el.dataset.vid + '/track', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (pts) {
        drawMap(el, pts);
        var msg = el.nextElementSibling && el.nextElementSibling.nextElementSibling;
        if (msg) msg.textContent = ' Auto-refreshing. Updated ' + new Date().toLocaleTimeString();
      }).catch(function () {});
  });
}
setInterval(refreshMaps, 30000);
initMaps(document);
