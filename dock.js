/* 全站移动端液态玻璃 Dock 的唯一实现。
   所有页面都不再写静态导航，避免首页/阅读器/设置页各有一套结构与样式。
   阅读器通过 window.__mjDockHidden 控制阅读时隐藏书架 Dock。 */
(() => {
  if (window.__mjDockReady) return;
  window.__mjDockReady = true;
  const path = location.pathname.replace(/\/+$/, '') || '/';
  const active = path === '/reader' ? '/reader'
    : path === '/settings' ? '/settings#me'
      : (path === '/merge' || path === '/sources' || path === '/book') ? '/merge'
        : '/';
  const items = [
    ['/', '⌂', '首页'],
    ['/merge', '⇄', '聚合'],
    ['/reader', '▤', '书架'],
    ['/settings#me', '◉', '我的'],
  ];
  let nav = document.getElementById('app-dock');
  if (!nav) {
    nav = document.createElement('nav');
    nav.id = 'app-dock';
    nav.setAttribute('aria-label', '移动端导航');
  }
  nav.className = 'mobile-dock liquid-dock';
  nav.replaceChildren();
  for (const [href, icon, label] of items) {
    const link = document.createElement('a');
    link.className = 'dock-item' + (href === active ? ' active' : '');
    link.href = href;
    if (href === active) link.setAttribute('aria-current', 'page');
    const mark = document.createElement('span');
    mark.className = 'dock-icon';
    mark.textContent = icon;
    const text = document.createElement('span');
    text.textContent = label;
    link.append(mark, text);
    nav.append(link);
  }
  nav.hidden = Boolean(window.__mjDockHidden);
  if (!nav.isConnected) document.body.append(nav);
  document.body.classList.add('mj-has-dock');

  // alpha.14：空闲时预取其他 Dock 目标页面，降低切页等待；当前页不重复预取。
  const dockTargets = ['/', '/merge', '/reader', '/settings#me'];
  const prefetchDock = () => {
    for (const href of dockTargets) {
      if (href === active) continue;
      try {
        if (document.querySelector(`link[rel="prefetch"][href="${CSS.escape(href)}"]`)) continue;
        const link = document.createElement('link');
        link.rel = 'prefetch';
        link.href = href;
        link.as = 'document';
        document.head.append(link);
      } catch { /* 旧浏览器忽略 */ }
    }
  };
  if ('requestIdleCallback' in window) window.requestIdleCallback(prefetchDock, { timeout: 1500 });
  else window.setTimeout(prefetchDock, 250);

  // 3.9.12：Dock 统一由 dock.css 管；这里只负责键盘时收起。
  // 旧逻辑用 visualViewport.height 当基线，键盘弹过一次后基线被永久改小，
  // 之后切页面 Dock 就会误判成“键盘还开着”而消失/跳动。改为 window.innerHeight
  // 做基线，并且不再在 focusin 时立刻隐藏，等视口真的变矮再收起。
  if (window.visualViewport && !window.__mjDockViewportBound) {
    window.__mjDockViewportBound = true;
    let baseline = window.innerHeight;
    let focusTimer = 0;
    const sync = () => {
      const height = window.innerHeight;
      const viewport = window.visualViewport.height;
      const keyboard = viewport < Math.min(height, baseline) * 0.72;
      document.body.classList.toggle('mj-keyboard-open', keyboard);
    };
    window.visualViewport.addEventListener('resize', sync, { passive: true });
    window.addEventListener('resize', () => {
      if (window.visualViewport.scale === 1) baseline = window.innerHeight;
      sync();
    }, { passive: true });
    window.addEventListener('orientationchange', () => {
      setTimeout(() => {
        baseline = window.innerHeight;
        sync();
      }, 180);
    });
    document.addEventListener('focusin', event => {
      if (!event.target.matches('input, textarea, [contenteditable="true"]')) return;
      clearTimeout(focusTimer);
      focusTimer = setTimeout(sync, 260);
    });
    document.addEventListener('focusout', () => {
      clearTimeout(focusTimer);
      focusTimer = setTimeout(sync, 160);
    });
  }
})();
