'use strict';
(() => {
  const pages = [
    ['/', 'Home'], ['/devices', 'Devices'], ['/map', 'Map'], ['/kiosk', 'Voice kiosk'], ['/home-assistant', 'Device inventory'],
    ['/queries', 'Information & sources'], ['/voices', 'Voices'], ['/cameras', 'Cameras'],
    ['/users', 'Users & access'], ['/account', 'My account'], ['/models', 'Model services'], ['/training', 'Training archive'], ['/bench', 'Audio bench'], ['/acoustics', 'Speaker comparison'],
  ];
  const host = document.querySelector('[data-adam-navigation]');
  if (!host) return;
  const current = pages.find(([path]) => path === location.pathname)?.[1] || 'ADAM';
  const brand = document.createElement('a'); brand.href = '/'; brand.textContent = 'ADAM'; brand.className = 'adam-nav-brand';
  const label = document.createElement('span'); label.textContent = current; label.className = 'adam-nav-current';
  const menu = document.createElement('details'); menu.className = 'adam-nav-menu';
  const button = document.createElement('summary'); button.textContent = 'Menu'; button.setAttribute('aria-label', 'Menu · '+current);
  const links = document.createElement('div'); links.className = 'adam-nav-links';
  for (const [path, name] of pages) {
    const link = document.createElement('a'); link.href = path; link.textContent = name;
    if (path === location.pathname) link.setAttribute('aria-current', 'page');
    links.append(link);
  }
  fetch('/api/auth/status').then(r=>r.json()).then(auth=>{
    if(!auth.authenticated)return;
    const user=auth.user;
    if(!user)return;
    const allowed=user.must_change_password?['/account']:user.role==='admin'?pages.map(p=>p[0]):['/devices','/map','/account'];
    for(const link of links.children)link.hidden=!allowed.includes(new URL(link.href).pathname);
    brand.href=user.must_change_password?'/account':user.role==='admin'?'/':'/devices';
  }).catch(()=>{});
  menu.append(button, links); host.append(brand, label, menu);
  document.addEventListener('click', event => { if (!menu.contains(event.target)) menu.open = false; });
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && menu.open) { menu.open = false; button.focus(); } });
})();
