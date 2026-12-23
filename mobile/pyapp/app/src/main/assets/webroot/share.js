(() => {
  const W = 1080;
  const H = 1440;

  function wrap(ctx, text, maxWidth) {
    const chars = Array.from(String(text || ''));
    const lines = [];
    let line = '';
    for (const char of chars) {
      if (ctx.measureText(line + char).width > maxWidth && line) {
        lines.push(line);
        line = char;
      } else line += char;
    }
    if (line) lines.push(line);
    return lines.slice(0, 4);
  }

  function rounded(ctx, x, y, width, height, radius) {
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + width, y, x + width, y + height, radius);
    ctx.arcTo(x + width, y + height, x, y + height, radius);
    ctx.arcTo(x, y + height, x, y, radius);
    ctx.arcTo(x, y, x + width, y, radius);
    ctx.closePath();
  }

  function draw(data = {}) {
    const canvas = document.createElement('canvas');
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext('2d');
    const accent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() || '#adddc6';

    const bg = ctx.createLinearGradient(0, 0, W, H);
    bg.addColorStop(0, '#0c1517');
    bg.addColorStop(.55, '#101b1d');
    bg.addColorStop(1, '#182326');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);

    const glow1 = ctx.createRadialGradient(170, 160, 10, 170, 160, 560);
    glow1.addColorStop(0, hexAlpha(accent, .30));
    glow1.addColorStop(1, hexAlpha(accent, 0));
    ctx.fillStyle = glow1;
    ctx.fillRect(0, 0, W, H);
    const glow2 = ctx.createRadialGradient(W - 120, H - 150, 10, W - 120, H - 150, 620);
    glow2.addColorStop(0, 'rgba(155,137,255,.22)');
    glow2.addColorStop(1, 'rgba(155,137,255,0)');
    ctx.fillStyle = glow2;
    ctx.fillRect(0, 0, W, H);

    ctx.strokeStyle = 'rgba(255,255,255,.07)';
    ctx.lineWidth = 1;
    for (let i = 0; i < 9; i++) {
      ctx.beginPath();
      ctx.arc(180, 180, 90 + i * 70, 0, Math.PI * 2);
      ctx.stroke();
    }

    // 顶部品牌
    ctx.fillStyle = accent;
    rounded(ctx, 76, 72, 54, 54, 15);
    ctx.fill();
    ctx.fillStyle = '#10251d';
    ctx.font = '800 30px "Microsoft YaHei UI", sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('漫', 103, 101);
    ctx.textAlign = 'left';
    ctx.fillStyle = '#eef7f2';
    ctx.font = '700 25px "Microsoft YaHei UI", sans-serif';
    ctx.fillText('漫卷', 148, 92);
    ctx.fillStyle = 'rgba(238,247,242,.45)';
    ctx.font = '11px monospace';
    ctx.fillText('MANJUAN · PRIVATE LIBRARY', 148, 114);

    ctx.fillStyle = 'rgba(255,255,255,.46)';
    ctx.font = '11px monospace';
    ctx.textAlign = 'right';
    ctx.fillText(data.kicker || 'READING POSTER', W - 76, 92);
    ctx.fillStyle = 'rgba(255,255,255,.24)';
    ctx.fillText(data.date || new Date().toLocaleDateString('zh-CN'), W - 76, 114);

    // 玻璃主卡
    ctx.save();
    const cardY = 238;
    const cardH = 636;
    ctx.fillStyle = 'rgba(255,255,255,.055)';
    ctx.strokeStyle = 'rgba(255,255,255,.14)';
    ctx.lineWidth = 1.2;
    rounded(ctx, 64, cardY, W - 128, cardH, 38);
    ctx.fill();
    ctx.stroke();
    ctx.save();
    rounded(ctx, 64, cardY, W - 128, cardH, 38);
    ctx.clip();
    const sheen = ctx.createLinearGradient(64, cardY, W - 64, cardY + cardH);
    sheen.addColorStop(0, 'rgba(255,255,255,.12)');
    sheen.addColorStop(.38, 'rgba(255,255,255,.015)');
    sheen.addColorStop(1, 'rgba(255,255,255,.06)');
    ctx.fillStyle = sheen;
    ctx.fillRect(64, cardY, W - 128, cardH);
    ctx.restore();

    // 右侧进度环，避免整张卡空洞
    const ringX = 872, ringY = 436, ringR = 106;
    ctx.beginPath();
    ctx.arc(ringX, ringY, ringR, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(255,255,255,.045)';
    ctx.fill();
    ctx.strokeStyle = 'rgba(255,255,255,.18)';
    ctx.lineWidth = 2;
    ctx.stroke();
    const ringRatio = Math.min(1, Math.max(0, Number(data.progress || 0)));
    ctx.beginPath();
    ctx.arc(ringX, ringY, ringR, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * ringRatio);
    ctx.strokeStyle = accent;
    ctx.lineWidth = 8;
    ctx.stroke();
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#f0f8f4';
    ctx.font = '700 44px "Microsoft YaHei UI", sans-serif';
    ctx.fillText(String(data.percent || '0%'), ringX, ringY - 4);
    ctx.fillStyle = 'rgba(237,247,242,.46)';
    ctx.font = '11px monospace';
    ctx.fillText(data.progressLabel || 'READING PROGRESS', ringX, ringY + 46);
    ctx.textAlign = 'left';
    ctx.textBaseline = 'alphabetic';

    ctx.fillStyle = hexAlpha(accent, .82);
    ctx.font = '10px monospace';
    ctx.fillText(data.label || 'NOW READING', 104, 296);

    ctx.fillStyle = '#f0f8f4';
    ctx.font = '700 58px "Microsoft YaHei UI", sans-serif';
    const titleLines = wrap(ctx, data.title || '未命名作品', 620).slice(0, 2);
    let ty = 374;
    titleLines.forEach(line => {
      ctx.fillText(line, 104, ty);
      ty += 70;
    });
    ctx.fillStyle = 'rgba(237,247,242,.58)';
    ctx.font = '21px "Microsoft YaHei UI", sans-serif';
    ctx.fillText(data.subtitle || '在漫卷继续读下去', 106, ty - 18);

    if (data.quote) {
      const quoteY = Math.max(520, ty + 54);
      ctx.fillStyle = 'rgba(255,255,255,.045)';
      rounded(ctx, 104, quoteY, 700, 112, 18);
      ctx.fill();
      ctx.fillStyle = hexAlpha(accent, .9);
      ctx.font = '700 28px "Microsoft YaHei UI", sans-serif';
      ctx.fillText('“', 124, quoteY + 42);
      ctx.fillStyle = 'rgba(237,247,242,.78)';
      ctx.font = 'italic 22px "Microsoft YaHei UI", sans-serif';
      wrap(ctx, data.quote, 640).slice(0, 2).forEach((line, index) => {
        ctx.fillText(line, 150, quoteY + 46 + index * 34);
      });
    }

    // 进度条
    const progress = Number(data.progress || 0);
    const barY = cardY + cardH - 62;
    ctx.fillStyle = 'rgba(255,255,255,.12)';
    rounded(ctx, 104, barY, 872, 12, 99);
    ctx.fill();
    const width = Math.max(12, 872 * Math.min(1, Math.max(0, progress)));
    const grad = ctx.createLinearGradient(104, barY, 976, barY);
    grad.addColorStop(0, accent);
    grad.addColorStop(.6, '#8fe7ff');
    grad.addColorStop(1, '#bbadff');
    ctx.fillStyle = grad;
    rounded(ctx, 104, barY, width, 12, 99);
    ctx.fill();
    ctx.fillStyle = 'rgba(237,247,242,.46)';
    ctx.font = '11px monospace';
    ctx.fillText('PROGRESS', 104, barY - 16);
    ctx.textAlign = 'right';
    ctx.fillStyle = accent;
    ctx.fillText(String(data.percent || ''), 976, barY - 16);
    ctx.textAlign = 'left';

    // 数据行
    const stats = data.stats || [];
    const statY = 944;
    stats.slice(0, 3).forEach((item, index) => {
      const x = 64 + index * 320;
      ctx.fillStyle = 'rgba(255,255,255,.045)';
      ctx.strokeStyle = 'rgba(255,255,255,.1)';
      rounded(ctx, x, statY, 304, 154, 24);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = accent;
      ctx.font = '700 38px "Microsoft YaHei UI", sans-serif';
      ctx.fillText(String(item.value ?? '—'), x + 24, statY + 62);
      ctx.fillStyle = 'rgba(237,247,242,.5)';
      ctx.font = '12px monospace';
      ctx.fillText(String(item.label || ''), x + 24, statY + 100);
      ctx.fillStyle = 'rgba(237,247,242,.2)';
      ctx.font = '10px monospace';
      ctx.fillText(`0${index + 1}`, x + 24, statY + 126);
    });

    // 底部：留白处放一句阅读宣言
    ctx.fillStyle = 'rgba(237,247,242,.4)';
    ctx.font = '15px "Microsoft YaHei UI", sans-serif';
    ctx.fillText(data.footer || '漫卷 · 多来源漫画与轻小说搜索', 64, 1240);
    ctx.fillStyle = 'rgba(237,247,242,.22)';
    ctx.font = '11px monospace';
    ctx.fillText('ONE SHELF · EVERY STORY · LOCAL FIRST', 64, 1270);

    ctx.textAlign = 'right';
    ctx.fillStyle = hexAlpha(accent, .72);
    ctx.font = '11px monospace';
    ctx.fillText('SCAN / SHARE THE READ', W - 64, 1240);
    ctx.fillStyle = 'rgba(237,247,242,.28)';
    ctx.fillText(new Date().toLocaleString('zh-CN'), W - 64, 1270);

    // 底部大号装饰页码
    ctx.textAlign = 'right';
    ctx.fillStyle = 'rgba(255,255,255,.05)';
    ctx.font = '700 150px "Microsoft YaHei UI", sans-serif';
    ctx.fillText('漫卷', W - 64, 1392);
    ctx.textAlign = 'left';

    // 角落光斑
    ctx.fillStyle = hexAlpha(accent, .40);
    ctx.beginPath();
    ctx.arc(W - 150, 190, 3, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = 'rgba(187,173,255,.45)';
    ctx.beginPath();
    ctx.arc(W - 190, 220, 2, 0, Math.PI * 2);
    ctx.fill();
    return canvas;
  }

  function hexAlpha(hex, alpha) {
    const value = String(hex).replace('#', '');
    if (value.length !== 6) return `rgba(173,221,198,${alpha})`;
    const r = parseInt(value.slice(0, 2), 16), g = parseInt(value.slice(2, 4), 16), b = parseInt(value.slice(4, 6), 16);
    return `rgba(${r},${g},${b},${alpha})`;
  }

  function show(canvas) {
    let layer = document.querySelector('#share-layer');
    if (!layer) {
      layer = document.createElement('div');
      layer.id = 'share-layer';
      layer.className = 'share-backdrop';
      layer.innerHTML = `<div class="share-modal" role="dialog" aria-modal="true">
        <button type="button" class="share-close" aria-label="关闭">×</button>
        <div class="share-preview"></div>
        <div class="share-actions">
          <a class="share-download" download="mangjuan-poster.png">保存海报</a>
          <button type="button" class="share-copy">分享</button>
          <span class="share-hint">手机端可直接保存到相册</span>
        </div></div>`;
      document.body.appendChild(layer);
      layer.querySelector('.share-close').addEventListener('click', () => layer.remove());
      layer.addEventListener('click', event => { if (event.target === layer) layer.remove(); });
    }
    const preview = layer.querySelector('.share-preview');
    preview.replaceChildren(canvas);
    const link = layer.querySelector('.share-download');
    const dataUrl = canvas.toDataURL('image/png');
    link.href = dataUrl;
    layer.querySelector('.share-copy').onclick = async () => {
      try {
        const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
        if (navigator.canShare && navigator.canShare({ files: [new File([blob], 'mangjuan-poster.png', { type: 'image/png' })] })) {
          await navigator.share({ files: [new File([blob], 'mangjuan-poster.png', { type: 'image/png' })], title: '漫卷阅读海报' });
        } else if (navigator.clipboard && window.ClipboardItem) {
          await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
          layer.querySelector('.share-hint').textContent = '已复制到剪贴板';
        } else {
          link.click();
        }
      } catch { link.click(); }
    };
  }

  async function poster(data) {
    const canvas = draw(data);
    show(canvas);
    window.MjAchievements?.record?.('share');
    return canvas;
  }

  function readingData() {
    const title = document.querySelector('#reading-title')?.textContent?.trim() || '漫卷阅读';
    const page = document.querySelector('#page-number')?.textContent?.trim() || '';
    const region = document.querySelector('#auto-region')?.textContent?.trim() || '';
    const match = page.match(/(\d+)\s*\/\s*(\d+)/);
    const ratio = match ? Math.min(1, Math.max(0, Number(match[1]) / Math.max(1, Number(match[2])))) : 0;
    return {
      kicker: 'READING POSTER', label: 'NOW READING',
      title, subtitle: '在漫卷继续读下去',
      quote: region ? `正在读：${region}` : '把喜欢的故事留在自己的书架上。',
      progress: ratio, percent: `${Math.round(ratio * 100)}%`, progressLabel: 'CHAPTER PROGRESS',
      stats: [
        { label: '当前位置', value: page || '—' },
        { label: '作品', value: title.slice(0, 6) },
        { label: '状态', value: '在读' },
      ],
    };
  }

  function checkinData(state = {}) {
    const pages = Number(state.pages || 0), seconds = Number(state.seconds || 0);
    const totalPages = Number(state.total_pages || 0), totalSeconds = Number(state.total_seconds || 0);
    const streak = Number(state.streak || 0);
    return {
      kicker: 'DAILY CHECK-IN', label: 'TODAY I READ',
      title: state.checked ? '今天已打卡' : '今天也要读一页',
      subtitle: `连续 ${state.streak || 0} 天 · ${state.points || 0} 积分`,
      quote: '阅读不是任务，是每天给自己留的一小块安静。',
      progress: Math.min(1, streak / 7),
      percent: `${streak} 天`,
      progressLabel: 'STREAK',
      stats: [
        { label: pages ? '今日页数' : '累计页数', value: pages || totalPages },
        { label: seconds ? '今日分钟' : '累计分钟', value: Math.floor((seconds || totalSeconds) / 60) },
        { label: '连续天数', value: streak },
      ],
    };
  }

  function bind() {
    const button = document.querySelector('#share-poster');
    if (button && !button.dataset.bound) {
      button.dataset.bound = '1';
      button.addEventListener('click', () => poster(readingData()));
    }
    const checkinShare = document.querySelector('#share-checkin');
    if (checkinShare && !checkinShare.dataset.bound) {
      checkinShare.dataset.bound = '1';
      checkinShare.addEventListener('click', async () => {
        try {
          const response = await fetch('/api/checkin?ts=' + Date.now(), { cache: 'no-store' });
          poster(checkinData(await response.json()));
        } catch { poster(checkinData(window.MjCheckin?.state || {})); }
      });
    }
  }

  window.MjShare = { poster, readingData, checkinData };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bind); else bind();
})();
