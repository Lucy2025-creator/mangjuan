/* 设置页：服务端项（翻译后端 / 搜索口味）走 /api/settings，
   阅读项（适配 / 背景 / 亮度 / 间距）直接写 localStorage，和 reader.js 用同一批键。 */
(() => {
  const $ = (id) => document.getElementById(id);
  const state = { settings: null };
  const element = (tag, className, text) => { const node = document.createElement(tag); if (className) node.className = className; if (text) node.textContent = text; return node; };

  function local(key, value) {
    try {
      if (value === undefined) {
        return localStorage.getItem('mangjuan:' + key) ?? localStorage.getItem(key);
      }
      localStorage.setItem(key, String(value));
      // reader.js 读的是 mangjuan: 前缀；设置页写入时同步一份，避免两边主题/亮度脱节
      localStorage.setItem('mangjuan:' + key, String(value));
      return value;
    } catch (error) {
      return null;
    }
  }

  function say(id, text, tone) {
    const node = $(id);
    if (!node) return;
    node.textContent = text || '';
    if (tone === 'ok') node.dataset.ok = '1';
    else if (tone === 'bad') node.dataset.ok = '0';
    else delete node.dataset.ok;
  }

  function syncProviderFields() {
    const mode = $('translate-provider').value;
    const cloud = mode === 'openai';
    const local = mode === 'device';
    const mtu = mode === 'mtu';
    $('translate-key-field').hidden = !(cloud || mtu);
    renderKeyControls();
    $('device-row').hidden = !local;
    $('translate-host').closest('.settings-field').hidden = local;
    $('translate-model').closest('.settings-field').hidden = local;
    $('translate-host').placeholder = mtu ? 'http://192.168.1.10:8000' : cloud ? 'https://api.siliconflow.cn' : 'http://192.168.1.10:11434';
    $('translate-model').placeholder = mtu ? 'openai / sakura / gemini（上游翻译器）' : cloud ? 'Qwen/Qwen2.5-VL-72B-Instruct' : 'qwen3-vl:4b';
    const modelLabel = $('translate-model-label');
    if (modelLabel) modelLabel.textContent = mtu ? '上游翻译器' : '模型名';
    const keyLabel = $('translate-key-label');
    if (keyLabel) keyLabel.textContent = mtu ? '会话令牌（必填，X-Session-Token）' : 'API Key（只存在本机 settings.json）';
    const preset = $('translate-model-preset');
    if (preset) preset.hidden = local;
    const prefField = $('translate-model-pref-field');
    if (prefField) prefField.hidden = local;
    renderModelPresets();
  }

  // alpha.7：按质量/速度档位从已安装的目录模型里挑推荐项；未安装项不会被自动选中。
  function applyModelPreference() {
    const pref = $('translate-model-pref');
    const catalog = state.settings?.translate?.state?.catalog || {};
    const models = Array.isArray(catalog.models) ? catalog.models : [];
    const installed = new Set(catalog.installed || []);
    const hint = $('translate-model-hint');
    if (!pref) return;
    local('translate-model-pref', pref.value);
    const tiers = {
      auto: ['balanced', 'speed', 'quality'],
      quality: ['quality', 'balanced', 'speed'],
      speed: ['speed', 'balanced', 'quality'],
    }[pref.value] || ['balanced', 'speed', 'quality'];
    const ordered = [];
    for (const tier of tiers) {
      for (const item of models) if ((item.tier || 'balanced') === tier) ordered.push(item);
    }
    const pick = ordered.find(item => installed.has(item.id) || installed.has(item.id + ':latest'));
    if (pick) {
      $('translate-model').value = pick.id;
      renderModelPresets();
      if (hint) hint.textContent = (pick.scenario || pick.size_note || '') + `；已选用推荐模型 ${pick.id}。`;
    } else if (hint) {
      hint.textContent = installed.size > 0 ? '当前已安装模型里没有匹配该档位的目录模型，已保留手动选择。' : '尚未检测到已安装的本地模型；安装后可再切换推荐偏好。';
    }
  }

  // alpha.6：按后端目录渲染模型推荐；已安装项标注，未在目录内的自定义模型名保留为手动输入。
  function renderModelPresets() {
    const preset = $('translate-model-preset');
    const hint = $('translate-model-hint');
    if (!preset) return;
    const catalog = state.settings?.translate?.state?.catalog || {};
    const models = Array.isArray(catalog.models) ? catalog.models : [];
    const installed = new Set(catalog.installed || []);
    const current = $('translate-model').value.trim();
    const known = models.map(item => item.id);
    preset.replaceChildren();
    if (!known.includes(current)) {
      const custom = document.createElement('option');
      custom.value = current;
      custom.textContent = current ? `自定义：${current}` : '自定义（手动输入）';
      preset.appendChild(custom);
    }
    for (const item of models) {
      const option = document.createElement('option');
      option.value = item.id;
      const mark = installed.has(item.id) ? '（已安装）' : '';
      option.textContent = `${item.label}${mark}`;
      option.selected = item.id === current;
      preset.appendChild(option);
    }
    const selected = models.find(item => item.id === current);
    if (hint) {
      if (selected) {
        const missing = current && !installed.has(current) && installed.size > 0;
        const scenario = selected.scenario ? `；${selected.scenario}` : '';
        const tierText = selected.tier ? `［${selected.tier === 'quality' ? '质量优先' : selected.tier === 'speed' ? '速度优先' : '均衡推荐'}］` : '';
        hint.textContent = tierText + selected.size_note + scenario + (missing ? '；当前模型未在本地检测到，翻译时将自动回退到已安装模型。' : '');
      } else {
        hint.textContent = '';
      }
    }
  }

  // alpha.9：展示本机空闲显存与按偏好+显存回退后的推荐模型；不自动选中未安装模型。
  function catalog() {
    return state.settings?.translate?.state?.catalog || {};
  }

  function renderVramHint(rec) {
    const hint = $('translate-vram-hint');
    if (!hint) return;
    const cat = catalog();
    const vram = (rec && rec.vram_free_mb !== undefined) ? rec.vram_free_mb : cat.vram_free_mb;
    const resident = (rec && rec.ollama_resident_mb !== undefined) ? rec.ollama_resident_mb : cat.ollama_resident_mb;
    const recommendation = (rec && rec.recommendation) || cat.recommendation || {};
    const recommended = recommendation.recommended || '';
    if (vram === null || vram === undefined) {
      hint.hidden = false;
      hint.textContent = '未检测到可用 NVIDIA GPU（显存查询不可用）；推荐模型按当前偏好选择，不自动切换未安装模型。';
      return;
    }
    const installed = new Set(cat.installed || []);
    const missing = recommended && !installed.has(recommended) && installed.size > 0;
    let text = `空闲显存约 ${vram} MB`;
    if (Number.isInteger(resident) && resident > 0) text += `；Ollama 已驻留约 ${resident} MB`;
    if (recommended) text += `；推荐模型 ${recommended}`;
    if (recommendation.fallback) text += '（显存/档位不足，已回退到轻量模型）';
    if (missing) text += '（本地未检测到，翻译时将自动回退到已安装模型）';
    hint.hidden = false;
    hint.textContent = text;
  }

  async function refreshRecommendation() {
    const pref = $('translate-model-pref')?.value || 'auto';
    try {
      const response = await fetch('/api/translate/recommendation?preference=' + encodeURIComponent(pref),
        { headers: { 'X-Mangjuan': 'reader' } });
      const data = await response.json();
      renderVramHint(data && data.ok ? data : null);
    } catch (error) {
      renderVramHint(null);
    }
  }

  async function clearFinishedCheckpoints() {
    const button = $('checkpoints-clear-finished');
    if (!button) return;
    button.disabled = true;
    try {
      const response = await fetch('/api/offline/checkpoints/clear-finished', {
        method: 'POST',
        headers: { 'X-Mangjuan': 'reader', 'Content-Type': 'application/json' },
        body: '{}',
      });
      const result = await response.json();
      if (result.ok) {
        say('checkpoints-clear-hint', `已清理 ${result.cleared ?? 0} 个读完断点（剩余 ${result.remaining ?? 0}）`, 'ok');
      } else {
        say('checkpoints-clear-hint', '清理失败：' + (result.error || '未知原因'), 'bad');
      }
    } catch (error) {
      say('checkpoints-clear-hint', '清理失败：' + error.message, 'bad');
    } finally {
      button.disabled = false;
    }
  }

  async function downloadModels() {
    const button = $('download-models');
    button.disabled = true;
    button.textContent = '下载中…';
    try {
      const response = await fetch('/api/translate/models', {
        method: 'POST',
        headers: { 'X-Mangjuan': 'reader' },
        body: '{}',
      });
      const result = await response.json();
      if (result.ok) {
        button.textContent = `已就绪：${(result.downloaded || []).join(' / ') || '全部'}`;
      } else {
        button.textContent = '下载失败，点这里重试';
        say('probe-hint', '语言包下载失败：' + (result.error || '未知原因'), 'bad');
      }
    } catch (error) {
      button.textContent = '下载失败，点这里重试';
      say('probe-hint', '语言包下载失败：' + error.message, 'bad');
    } finally {
      button.disabled = false;
    }
  }

  // alpha.17：已有密钥时显示“清除已保存密钥”按钮与状态徽标；未设置时隐藏/禁用。
  function renderKeyControls() {
    const tr = state.settings?.translate || {};
    const keySet = Boolean(tr.api_key_set);
    const field = $('translate-key-field');
    const badge = $('translate-key-state');
    const row = $('translate-key-clear-row');
    const btn = $('translate-key-clear');
    if (badge) {
      badge.hidden = !keySet;
      badge.textContent = keySet ? (tr.api_key_mask || '已保存') : '未设置';
    }
    if (row && btn) {
      row.hidden = !(keySet && field && !field.hidden);
      btn.hidden = !keySet;
      btn.disabled = !keySet;
    }
  }

  async function clearApiKey() {
    const btn = $('translate-key-clear');
    const tr = state.settings?.translate || {};
    if (!tr.api_key_set) return;
    if (!window.confirm('确定要从本机清除已保存的 API Key 吗？清除后不会回显密钥，需要时需重新填写。')) return;
    if (btn) btn.disabled = true;
    say('translate-key-hint', '正在清除本机密钥…');
    try {
      const { ok, data } = await post({ translate: { clear_api_key: true } });
      if (!ok) throw new Error((data && data.error) || '清除失败');
      if (data && data.settings) paint(data.settings);
      say('translate-key-hint', '已清除已保存的密钥', 'ok');
    } catch (error) {
      if (btn) btn.disabled = false;
      say('translate-key-hint', String(error.message || error), 'bad');
    }
  }

  function paint(settings) {
    state.settings = settings;
    const tr = settings.translate || {};
    $('translate-provider').value = tr.provider || 'ollama';
    $('translate-host').value = tr.host || '';
    // 密钥不回显真值：输入框留空，placeholder 展示掩码/“留空保留”提示；
    // 保存时输入框为空即不提交 api_key，后端保留原密钥。
    const keyInput = $('translate-key');
    keyInput.value = '';
    keyInput.placeholder = tr.api_key_set ? (tr.api_key_mask || '已保存（留空保留）') : 'sk-…';
    $('translate-model').value = tr.model || '';
    syncProviderFields();
    renderKeyControls();
    renderModelPresets();
    renderVramHint();
    $('translate-language').value = tr.language || 'auto';
    $('translate-strategy').value = tr.provider_strategy || 'auto';
    $('translate-quality').value = tr.quality_threshold ?? 70;
    $('translate-retries').value = String(tr.quality_retries ?? 1);
    const rd = settings.reader || {};
    $('reader-fit').value = local('fit') || rd.fit || 'page';
    $('reader-theme').value = local('reader-theme') || rd.theme || 'dark';
    $('reader-brightness').value = local('brightness') || rd.brightness || 100;
    $('reader-gap').value = rd.gap ?? 6;
    $('read-brightness').textContent = $('reader-brightness').value;
    $('read-gap').textContent = $('reader-gap').value;
    const se = settings.search || {};
    $('search-languages').value = se.languages || 'all';
    $('search-wide').checked = se.wide !== false;
    const pe = settings.personal || {};
    $('personal-tags').value = (pe.tags || []).join(', ');
    for (const box of document.querySelectorAll('#personal-langs input')) {
      box.checked = (pe.languages || []).includes(box.value);
    }
    $('personal-accent').value = pe.accent || 'mint';
    $('personal-glass').value = pe.glass ?? 72;
    $('personal-glass-value').textContent = $('personal-glass').value;
    $('personal-density').value = pe.density || 'comfortable';
    $('personal-font').value = pe.font || 'sans';
    $('personal-goal').value = pe.daily_goal ?? 20;
    $('personal-custom-accent').value = pe.custom_accent || '#6ef2c4';
    $('personal-font-scale').value = String(pe.font_scale ?? 1);
    $('personal-radius').value = pe.radius || 'standard';
    $('personal-contrast').checked = pe.contrast === 'high';
    $('personal-reduce-motion').checked = Boolean(pe.reduce_motion);
    $('personal-eye-care').checked = Boolean(pe.eye_care);
    $('personal-eye-warmth').value = pe.eye_warmth ?? 45;
    $('personal-eye-warmth-value').textContent = $('personal-eye-warmth').value;
    document.documentElement.dataset.mjFont = pe.font || 'sans';
    document.documentElement.dataset.accent = pe.accent || 'mint';
    window.MjAppearance?.fromPersonal?.(pe);
    const up = settings.update || {};
    $('update-url').value = up.url || '';
    $('update-auto').checked = up.auto_check !== false;
    if (window.MjUpdate) {
      try {
        let name = '';
        try { name = MjUpdate.getVersionName(); } catch (e) {}
        const code = MjUpdate.getVersion();
        $('update-version').textContent = name && name !== '?'
          ? `当前版本 ${name}（versionCode ${code}）`
          : `当前版本 ${code}`;
      } catch (e) {}
    }
    if (up.repo) $('update-repo').value = up.repo;
    const st = tr.state;
    if (st) {
      $('translate-state').textContent = st.ok ? '翻译服务可用' : '翻译服务未连通';
      $('translate-state').dataset.ok = st.ok ? '1' : '0';
      if (!st.ok && st.message) say('probe-hint', st.message);
    }
  }

  async function load() {
    try {
      const response = await fetch('/api/settings', { headers: { 'X-Mangjuan': 'reader' } });
      paint(await response.json());
    } catch (error) {
      say('save-hint', '读取设置失败：' + error, 'bad');
    }
  }

  function glossaryToText(data) {
    const rows = Array.isArray(data?.entries) ? data.entries : [];
    return rows.map(row => {
      const term = row.term || '';
      const target = row.target || '';
      const aliases = Array.isArray(row.aliases) ? row.aliases.filter(Boolean) : [];
      return term + '=' + target + (aliases.length ? '|' + aliases.join(',') : '');
    }).join('\n');
  }

  function textToGlossary(text) {
    const entries = [];
    for (const rawLine of String(text || '').split(/\r?\n/)) {
      const line = rawLine.trim();
      if (!line || line.startsWith('#')) continue;
      const pivot = line.indexOf('=');
      if (pivot <= 0) continue;
      const term = line.slice(0, pivot).trim();
      let right = line.slice(pivot + 1).trim();
      let aliases = [];
      const bar = right.indexOf('|');
      if (bar >= 0) {
        aliases = right.slice(bar + 1).split(/[,，]/).map(value => value.trim()).filter(Boolean);
        right = right.slice(0, bar).trim();
      }
      if (term && right) entries.push({ term, target: right, aliases });
    }
    return entries;
  }

  async function loadGlossary() {
    try {
      const response = await fetch('/api/translate/glossary', { headers: { 'X-Mangjuan': 'reader' } });
      const data = await response.json();
      if (data && data.error) throw new Error(data.error);
      if ($('translate-glossary')) $('translate-glossary').value = glossaryToText(data);
      say('translate-glossary-hint', `已加载 ${(data.entries || []).length} 条术语`);
    } catch (error) {
      say('translate-glossary-hint', '术语表读取失败：' + (error.message || error), 'bad');
    }
  }

  async function saveGlossary() {
    const button = $('translate-glossary-save');
    if (button) button.disabled = true;
    const entries = textToGlossary($('translate-glossary')?.value || '');
    try {
      const response = await fetch('/api/translate/glossary', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ entries }),
      });
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || '术语表保存失败');
      say('translate-glossary-hint', `已保存 ${(data.entries || entries).length} 条术语`, 'ok');
      if ($('translate-glossary')) $('translate-glossary').value = glossaryToText(data);
    } catch (error) {
      say('translate-glossary-hint', String(error.message || error), 'bad');
    } finally {
      if (button) button.disabled = false;
    }
  }

  function payload() {
    const keyValue = $('translate-key').value.trim();
    return {
      translate: {
        provider: $('translate-provider').value,
        host: $('translate-host').value.trim(),
        model: $('translate-model').value.trim(),
        language: $('translate-language').value,
        provider_strategy: $('translate-strategy')?.value || 'auto',
        quality_threshold: Number($('translate-quality')?.value ?? 70),
        quality_retries: Number($('translate-retries')?.value ?? 1),
        // 输入框留空则不提交 api_key：后端保留原密钥，避免空占位把真值覆盖为空。
        ...(keyValue ? { api_key: keyValue } : {}),
      },
      reader: {
        fit: $('reader-fit').value,
        theme: $('reader-theme').value,
        brightness: Number($('reader-brightness').value),
        gap: Number($('reader-gap').value),
      },
      search: {
        languages: $('search-languages').value,
        wide: $('search-wide').checked,
      },
      personal: {
        tags: $('personal-tags').value.split(/[,，、\s]+/).map(value => value.trim()).filter(Boolean).slice(0, 12),
        languages: [...document.querySelectorAll('#personal-langs input:checked')].map(box => box.value),
        accent: $('personal-accent').value,
        custom_accent: $('personal-custom-accent').value,
        font: $('personal-font').value,
        radius: $('personal-radius').value,
        font_scale: Number($('personal-font-scale').value),
        contrast: $('personal-contrast').checked ? 'high' : 'normal',
        reduce_motion: $('personal-reduce-motion').checked,
        eye_care: $('personal-eye-care').checked,
        eye_warmth: Number($('personal-eye-warmth').value),
        glass: Number($('personal-glass').value),
        density: $('personal-density').value,
        daily_goal: Number($('personal-goal').value),
      },
      update: {
        url: $('update-url').value.trim(),
        repo: $('update-repo').value.trim(),
        auto_check: $('update-auto').checked,
      },
    };
  }

  async function post(body) {
    const response = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
      body: JSON.stringify(body),
    });
    return { ok: response.ok, data: await response.json() };
  }

  function setDirty(dirty) {
    const footer = $('settings-footer');
    if (!footer) return;
    footer.dataset.dirty = dirty ? '1' : '0';
    const label = $('save-label');
    const state = $('save-state');
    if (label) label.textContent = dirty ? '保存更改' : '保存更改';
    if (state) state.textContent = dirty ? '有未保存的更改' : '设置已同步';
  }

  function markDirty() { setDirty(true); }

  async function save() {
    const button = $('save');
    button.disabled = true;
    setDirty(true);
    if ($('save-state')) $('save-state').textContent = '正在保存…';
    say('save-hint', '正在写入本机设置…');
    const body = payload();
    try {
      const { ok, data } = await post(body);
      if (!ok) throw new Error((data && data.error) || '保存失败');
      local('fit', body.reader.fit);
      local('reader-theme', body.reader.theme);
      local('brightness', body.reader.brightness);
      local('gap', body.reader.gap);
      local('app-font', body.personal.font);
      document.documentElement.dataset.mjFont = body.personal.font;
      window.MjAppearance?.fromPersonal?.(body.personal);
      local('translation-language', body.translate.language);
      paint(data.settings);
      setDirty(false);
      say('save-hint', '已保存，返回首页后生效', 'ok');
    } catch (error) {
      setDirty(true);
      say('save-hint', String(error.message || error), 'bad');
    } finally {
      button.disabled = false;
    }
  }

  function resetDefaults() {
    $('personal-accent').value = 'mint';
    $('personal-font').value = 'sans';
    $('personal-glass').value = 72;
    $('personal-glass-value').textContent = '72';
    $('personal-density').value = 'comfortable';
    $('personal-custom-accent').value = '#6ef2c4';
    $('personal-font-scale').value = '1';
    $('personal-radius').value = 'standard';
    $('personal-contrast').checked = false;
    $('personal-reduce-motion').checked = false;
    $('personal-eye-care').checked = false;
    $('personal-eye-warmth').value = 45;
    $('personal-eye-warmth-value').textContent = '45';
    $('personal-goal').value = 20;
    $('reader-fit').value = 'page';
    $('reader-theme').value = 'dark';
    $('reader-brightness').value = 100;
    $('read-brightness').textContent = '100';
    $('reader-gap').value = 6;
    $('read-gap').textContent = '6';
    $('search-languages').value = 'all';
    $('search-wide').checked = true;
    for (const box of document.querySelectorAll('#personal-langs input')) box.checked = false;
    document.documentElement.dataset.mjFont = 'sans';
    document.documentElement.dataset.accent = 'mint';
    window.MjAppearance?.fromPersonal?.({ accent: 'mint', custom_accent: '#6ef2c4', font: 'sans', radius: 'standard', font_scale: 1, contrast: 'normal', reduce_motion: false, eye_care: false, eye_warmth: 45 });
    setDirty(true);
    say('save-hint', '已恢复界面默认值，点击「保存更改」后写入', 'ok');
  }

  async function probe() {
    say('probe-hint', '正在连接 …');
    try {
      const { ok, data } = await post({
        translate: {
          provider: $('translate-provider').value,
        host: $('translate-host').value.trim(),
          model: $('translate-model').value.trim(),
        },
      });
      if (!ok) throw new Error((data && data.error) || '连接失败');
      const st = data.translate || {};
      if (st.ok) {
        say('probe-hint', '连接成功 · 模型 ' + (st.models || []).join(' / '), 'ok');
        $('translate-state').textContent = '翻译服务可用';
        $('translate-state').dataset.ok = '1';
      } else {
        say('probe-hint', st.message || '连不上', 'bad');
        $('translate-state').textContent = '翻译服务未连通';
        $('translate-state').dataset.ok = '0';
      }
    } catch (error) {
      say('probe-hint', String(error.message || error), 'bad');
    }
  }

  async function checkUpdate() {
    const url = $('update-url').value.trim();
    const repo = $('update-repo').value.trim();
    if (window.MjUpdate) {
      // 手机 App：走原生下载+系统安装器
      if (!url && !repo) { say('update-hint', '请先填 GitHub 仓库或清单地址', 'bad'); return; }
      say('update-hint', '正在检查 …');
      try { MjUpdate.checkUpdate(repo, url); } catch (e) { say('update-hint', '检查失败：' + e.message, 'bad'); }
      return;
    }
    // 桌面浏览器：只核对版本号，给出提示
    if (!url && !repo) { say('update-hint', '请先填写仓库或清单地址', 'bad'); return; }
    say('update-hint', '正在检查 …');
    try {
      if (repo) {
        const response = await fetch(`https://api.github.com/repos/${repo}/releases/latest`);
        const release = await response.json();
        if (!response.ok) throw new Error(release.message || 'GitHub 返回异常');
        const asset = (release.assets || []).find((row) => row.name.endsWith('.apk'));
        say('update-hint', `最新发布 ${release.tag_name}`
          + (asset ? ` · 资产 ${asset.name}` : ' · 该发布没有 .apk 资产'), asset ? 'ok' : 'bad');
        return;
      }
      const response = await fetch(url);
      const manifest = await response.json();
      const remote = manifest.versionCode || 0;
      say('update-hint', remote > 0
        ? `清单版本 ${manifest.versionName || remote}（versionCode ${remote}）。手机 App 内可直接下载安装。`
        : '清单缺少 versionCode', remote > 0 ? 'ok' : 'bad');
    } catch (error) {
      say('update-hint', '检查失败：' + error.message, 'bad');
    }
  }

  function askNotifications() {
    if (!window.MjUpdate || !MjUpdate.askNotifications) {
      say('update-hint', '只有手机 App 里能申请通知权限', 'bad');
      return;
    }
    try {
      MjUpdate.askNotifications();
      say('update-hint', '已弹出系统通知授权，请选择允许', 'ok');
    } catch (error) {
      say('update-hint', '申请失败：' + error.message, 'bad');
    }
  }

  function refreshDiagnostics() {
    const box = $('diag-output');
    const hint = $('diag-hint');
    if (!box) return;
    if (!window.MjUpdate || !MjUpdate.deviceInfo) {
      box.dataset.level = '';
      box.textContent = '桌面浏览器没有原生环境信息；安装 App 后这里会显示 ABI、页大小、WebView 版本和上次崩溃记录。';
      if (hint) hint.textContent = '当前是浏览器';
      return;
    }
    try {
      const data = JSON.parse(MjUpdate.deviceInfo());
      const page = Number(data.pageSize) || 0;
      const lines = [
        '版本：' + (data.version || '?'),
        '型号：' + (data.model || '?'),
        '系统：' + (data.android || '?'),
        'ABI：' + (data.abis || '?'),
        '页大小：' + (data.pageSize || '?') + (page >= 16384 ? '（16 KB，需 16 KB 对齐原生库）' : page ? '（4 KB）' : ''),
        'WebView：' + (data.webview || '?'),
        'Python：' + (data.pythonStarted ? '已启动' : ('未启动 · ' + (data.pythonError || ''))),
        '上次异常退出：' + (data.previousRun ? '有记录' : '无'),
        '崩溃记录：' + (data.crash ? '有（见下）' : '无'),
      ];
      const bad = !data.pythonStarted || /unavailable|none/i.test(String(data.webview));
      box.dataset.level = bad ? 'bad' : '';
      box.textContent = lines.join('\n')
        + (data.previousRun ? '\n\n--- 上次退出 ---\n' + data.previousRun : '')
        + (data.crash ? '\n\n--- 最近崩溃 ---\n' + data.crash.slice(-3500) : '');
      if (hint) hint.textContent = bad ? '发现兼容层缺失项' : '环境正常';
    } catch (error) {
      box.dataset.level = 'bad';
      box.textContent = '读取诊断失败：' + (error.message || error);
    }
  }

  function publishUpdate() {    const repo = $('update-repo').value.trim();
    const token = $('publish-token').value.trim();
    const tag = $('publish-tag').value.trim() || 'v3.7';
    if (!window.MjUpdate || !MjUpdate.publish) {
      say('publish-hint', '发布需要在手机 App 里操作；桌面端请运行 mobile/publish_update.ps1', 'bad');
      return;
    }
    if (!repo) { say('publish-hint', '请先填写上面的 GitHub 仓库', 'bad'); return; }
    if (!token) { say('publish-hint', '请填入 GitHub Token', 'bad'); return; }
    say('publish-hint', '正在发布，安装包较大，请保持网络…');
    try {
      MjUpdate.publish(repo, token, tag, '漫卷 ' + tag);
    } catch (error) {
      say('publish-hint', '发布失败：' + error.message, 'bad');
    }
  }

  async function networkProbe() {    say('network-hint', '正在测出口 …');
    try {
      const response = await fetch('/api/network', { headers: { 'X-Mangjuan': 'reader' } });
      const data = await response.json();
      const current = data.current || {};
      if ($('network-mode') && data.mode) $('network-mode').value = data.mode;
      const shown = data.configured_proxy || '';
      if (shown && !shown.includes('***')) $('network-proxy').value = shown;
      $('network-auto').checked = data.mode === 'auto' || (data.mode === undefined && data.auto !== false);
      $('network-state').textContent = current.ok ? `出口可用 · ${current.ms}ms` : '出口不通';
      $('network-state').dataset.ok = current.ok ? '1' : '0';
      say('network-hint', `${data.mode ? '模式 ' + $('network-mode').selectedOptions[0].textContent + ' · ' : ''}${current.proxy || '直连'} · HTTP ${current.status || 0} · ${current.ms}ms`
        + (data.direct && data.direct.ok ? `（直连 ${data.direct.ms}ms 也通）` : '（直连不通）'),
        current.ok ? 'ok' : 'bad');
    } catch (error) {
      say('network-hint', '测出口失败：' + error.message, 'bad');
    }
  }

  async function networkSuggest() {
    const box = $('network-suggests');
    box.hidden = false;
    box.innerHTML = '<span class="quiet-text">正在逐个候选做真实请求验证 …</span>';
    say('network-hint', '自动发现只作建议，不会自动保存');
    try {
      const response = await fetch('/api/network/suggest?limit=10', { headers: { 'X-Mangjuan': 'reader' } });
      const data = await response.json();
      const rows = data.candidates || [];
      if (!rows.length) {
        box.innerHTML = '<span class="quiet-text">没有发现经过真实请求验证的本机代理端口；可手动填写 HTTP/SOCKS5 地址。</span>';
        say('network-hint', '未发现可用本机代理', 'bad');
        return;
      }
      box.replaceChildren();
      for (const row of rows) {
        const button = element('button', 'quiet', `${row.proxy} · ${row.ms}ms`);
        button.type = 'button';
        button.title = row.verified ? '已通过真实请求验证，点击应用' : '验证未通过';
        button.addEventListener('click', async () => {
          if ($('network-mode')) $('network-mode').value = row.scheme === 'socks5h' ? 'socks5' : 'http';
          $('network-proxy').value = row.proxy;
          $('network-auto').checked = false;
          markDirty();
          await saveNetwork();
        });
        box.append(button);
      }
      say('network-hint', `发现 ${rows.length} 个已真实验证的候选，可点击选用`, 'ok');
    } catch (error) {
      box.innerHTML = '';
      say('network-hint', '自动发现失败：' + error.message, 'bad');
    }
  }

  function regionLabel(code) {
    return ({ JP: '日本', KR: '韩国', US: '美国', EU: '欧洲', SG: '新加坡', SEA: '东南亚', CN: '中国大陆', HK: '香港', TW: '台湾' })[code] || code || '未知';
  }

  function timingText(node) {
    if (!node) return '';
    if (!node.ok) return node.error || '失败';
    return `${node.ms || 0}ms（DNS ${node.dns_ms ?? '—'} / TCP ${node.tcp_ms ?? '—'} / TLS ${node.tls_ms ?? '—'} / HTTP ${node.http_ms ?? '—'} / 首字节 ${node.ttfb_ms ?? '—'}ms）`;
  }

  function v2rayOrb(kind) {
    const orb = $('v2ray-orb');
    if (!orb) return;
    orb.classList.remove('ok', 'bad');
    if (kind) orb.classList.add(kind);
  }

  function renderV2rayReport(data) {
    const report = $('v2ray-report');
    if (!report) return;
    const direct = data.direct_egress || {};
    const via = data.proxy_egress || {};
    const egress = document.createElement('div');
    egress.className = 'v2ray-egress';
    egress.innerHTML = `<span>直连出口 <b>${direct.ip || '—'}</b> ${regionLabel(direct.country)}${direct.ok ? ' · ' + direct.ms + 'ms' : ' · ' + (direct.error || '不通')}</span>`
      + `<span>代理出口 <b>${via.ip || '—'}</b> ${via.error === 'no_proxy' ? '未配置' : regionLabel(via.country) + (via.ok ? ' · ' + via.ms + 'ms' : ' · ' + (via.error || '不通'))}</span>`
      + `<span>${data.vpn_active ? '系统 VPN 出口已计入节点测试' : '实测节点'} <b>${data.v2ray?.reachable || 0}</b> / ${data.v2ray?.count || 0} 个入口真实可用</span>`;
    const sites = document.createElement('div');
    for (const row of data.sites || []) {
      const line = document.createElement('div');
      line.className = 'v2ray-site';
      const head = document.createElement('div');
      head.className = 'v2ray-site-head';
      head.innerHTML = `<strong>${row.name}${row.source ? ` · ${row.source}` : ''}${row.category ? ` · ${row.category}` : ''}</strong><small>直连 ${row.direct?.ok ? row.direct.ms + 'ms' : '失败'} · 代理 ${row.proxy?.error === 'no_proxy' ? '未配置' : row.proxy?.ok ? row.proxy.ms + 'ms' : '失败'}</small>`;
      const conclusion = document.createElement('p');
      conclusion.textContent = row.conclusion || '';
      line.append(head, conclusion);
      const detail = document.createElement('p');
      detail.className = 'v2ray-timing';
      detail.textContent = `直连：${timingText(row.direct)} ｜ 代理：${timingText(row.proxy)}`
        + (row.suggested_region ? ` ｜ 建议节点：${regionLabel(row.suggested_region)}${row.cdn ? ' · ' + row.cdn : ''}` : '');
      line.append(detail);
      const chips = document.createElement('div');
      chips.className = 'region-chips';
      for (const code of row.regions || []) chips.append(element('span', 'region-chip',
        `${regionLabel(code)} · ${row.region_hint || ''}`));
      if (row.suggested_region) chips.append(element('span', 'region-chip', `建议 ${regionLabel(row.suggested_region)}`));
      line.append(chips);
      sites.append(line);
    }
    const recs = document.createElement('div');
    recs.className = 'v2ray-site';
    const recHead = document.createElement('div');
    recHead.className = 'v2ray-site-head';
    recHead.innerHTML = `<strong>按来源域名的地区建议</strong><small>直连/代理各实测一次 · ${data.source_sites || (data.sites || []).length} 个代表域名</small>`;
    const recChips = document.createElement('div');
    recChips.className = 'region-chips';
    for (const rec of data.recommendations || []) {
      recChips.append(element('span', 'region-chip', `${rec.label} · ${rec.hint} · ${(rec.sites || []).slice(0, 3).join(' / ')}`));
    }
    recs.append(recHead, recChips);
    report.replaceChildren(egress, sites, recs);
    report.hidden = false;
  }

  async function detectV2ray() {
    say('network-hint', '正在扫描端口并做真实节点连通性测试 …');
    v2rayOrb('');
    try {
      const response = await fetch('/api/network/v2ray', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' }, body: '{"save":true}' });
      const data = await response.json();
      const found = data.found || [];
      const usable = found.filter(item => item.reachable && item.port > 0);
      const vpnMode = data.mode === 'vpn' || (data.vpn && data.vpn.active);
      const tunnelMode = data.mode === 'tun';
      if (tunnelMode) {
        const direct = data.direct || {};
        const system = data.system_proxy || '';
        $('v2ray-state').textContent = direct.ok
          ? `V2Ray：${system ? '系统代理' : '系统 TUN'}已接管 · ${regionLabel(direct.country)}`
          : `V2Ray：${system ? '系统代理' : '系统 TUN'}已接管，但出口不通`;
        $('v2ray-detail').textContent = direct.ok
          ? `${direct.ip || '—'} · ${direct.city || ''} · ${direct.ms || 0}ms · ${system || (data.tunnel_adapters || [])[0] || 'TUN'} · 直连出口即节点出口`
          : '系统 TUN/系统代理已开启，但出口探测失败：检查节点、分应用代理或代理软件是否真的在运行';
        v2rayOrb(direct.ok ? 'ok' : 'bad');
        say('network-hint', direct.ok
          ? `已检出系统 TUN/系统代理并真实联动：${regionLabel(direct.country)} ${direct.ip || ''}，不需要再填本地端口`
          : '已检出系统 TUN/系统代理，但出口不通；换节点或检查分应用代理后重试', direct.ok ? 'ok' : 'bad');
      } else if (vpnMode) {
        const direct = data.direct || {};
        $('v2ray-state').textContent = direct.ok ? `V2Ray：系统 VPN 已接管 · ${regionLabel(direct.country)}` : 'V2Ray：系统 VPN 已开启，但出口不通';
        $('v2ray-detail').textContent = direct.ok
          ? `${direct.ip || '—'} · ${direct.city || ''} · ${direct.ms || 0}ms · 接口 ${data.vpn.interface || 'tun'} · 系统级 VPN 流量已生效`
          : '系统 VPN 在，但出口探测失败：检查 V2RayNG 节点或分应用代理设置';
        v2rayOrb(direct.ok ? 'ok' : 'bad');
        say('network-hint', direct.ok
          ? `已真实联动系统 VPN：当前出口 ${regionLabel(direct.country)} ${direct.ip || ''}，不需要再填本地端口`
          : '检测到系统 VPN，但出口不通；请在 V2RayNG 里换节点或关闭分应用代理后重试', direct.ok ? 'ok' : 'bad');
      } else if (found.length) {
        const best = usable[0] || found[0];
        const egress = best.egress || {};
        $('v2ray-state').textContent = usable.length
          ? `V2Ray：${usable.length} 个入口真实可用`
          : `V2Ray：发现 ${found.length} 个端口，但节点不通`;
        $('v2ray-detail').textContent = found.map(item => {
          const mat = item.probe?.ok || item.egress?.ok ? ' ✓' : ' ×';
          return `${item.port} ${item.scheme}${mat}${item.country ? ' ' + regionLabel(item.country) : ''}`;
        }).join(' · ');
        v2rayOrb(usable.length ? 'ok' : 'bad');
        if (data.saved) {
          $('network-proxy').value = data.saved;
          $('network-auto').checked = false;
          say('network-hint', `已自动选用 ${data.saved}${egress.ip ? ' · 出口 ' + egress.ip : ''}${best.latency_ms ? ' · ' + best.latency_ms + 'ms' : ''}`,
            'ok');
          await networkProbe();
        } else {
          say('network-hint', usable.length
            ? `新增可用节点 ${usable.length} 个；已测出口 IP/国家，不只是端口 open`
            : '端口开着但出口不通：检查节点、系统 VPN 或代理软件 allow-lan', usable.length ? 'ok' : 'bad');
        }
      } else {
        const direct = data.direct || {};
        $('v2ray-state').textContent = direct.ok
          ? `V2Ray：未发现本地端口 · 直连出口 ${regionLabel(direct.country)}`
          : 'V2Ray：未发现本地端口';
        $('v2ray-detail').textContent = direct.ok
          ? `${direct.ip || '—'} · ${direct.city || ''} · ${direct.ms || 0}ms · 若已开 V2RayNG VPN，这就是节点出口；也可填局域网 HTTP/SOCKS 端口`
          : '若手机开着 V2RayNG VPN，直连出口就是节点出口；也可以填局域网 HTTP/SOCKS 端口';
        v2rayOrb(direct.ok ? 'ok' : 'bad');
        say('network-hint', direct.ok
          ? `没有发现本地代理端口；当前直连出口 ${regionLabel(direct.country)} ${direct.ip || ''}，VPN 模式下可直接用这个出口`
          : '没有发现本地代理端口；VPN 模式下请直接用「节点体检」看直连出口', direct.ok ? 'ok' : 'bad');
      }
    } catch (error) {
      say('network-hint', '检测 V2Ray 失败：' + error.message, 'bad');
    }
  }

  async function v2rayDiagnose() {
    const button = $('v2ray-diagnose');
    button.disabled = true;
    say('network-hint', '正在按站点做直连/代理双测，约 20–40 秒 …');
    try {
      const proxy = $('network-proxy').value.trim();
      const response = await fetch('/api/network/diagnose' + (proxy ? '?proxy=' + encodeURIComponent(proxy) : ''));
      const data = await response.json();
      const direct = data.direct_egress || {};
      const routeLabel = data.route_mode === 'vpn' ? '系统 VPN'
        : data.route_mode === 'tun' ? '系统 TUN' : '直连';
      $('v2ray-state').textContent = `V2Ray：${routeLabel}出口 ${regionLabel(direct.country)}`;
      $('v2ray-detail').textContent = direct.ok
        ? `${direct.ip || '—'} · ${direct.city || ''}${data.system_route ? ' · 已按真实节点出口测试站点' : ''}` : '出口读取失败';
      v2rayOrb(direct.ok ? 'ok' : 'bad');
      renderV2rayReport(data);
      const okCount = (data.sites || []).filter(row => row.direct?.ok || row.proxy?.ok).length;
      say('network-hint', `${okCount} / ${(data.sites || []).length} 个代表站点至少一种出口可用；已给出地区节点建议`, okCount ? 'ok' : 'bad');
    } catch (error) {
      say('network-hint', '节点体检失败：' + error.message, 'bad');
    } finally {
      button.disabled = false;
    }
  }

  async function networkScan() {
    const list = $('network-list');
    list.hidden = false;
    list.innerHTML = '<li class="network-row">正在逐个体检来源 …</li>';
    say('network-hint', '批量体检中，约半分钟');
    try {
      const response = await fetch('/api/network/sources', { headers: { 'X-Mangjuan': 'reader' } });
      const data = await response.json();
      const rows = data.results || [];
      const recs = (data.recommendations || []).map(rec => `${rec.label}${rec.hint ? '（' + rec.hint + '）' : ''}: ${(rec.sites || []).slice(0, 3).join(' / ')}`).join(' · ');
      list.innerHTML = rows.map((row) => `<li class="network-row" data-ok="${row.ok ? 1 : 0}">`
        + `<span>${row.ok ? '✔' : '✘'} ${row.name}${row.regions?.hint ? ` · ${row.regions.hint}` : ''}</span>`
        + `<b>${row.ok ? row.status + ' · ' + row.ms + 'ms' : (row.error || row.status)}</b></li>`).join('');
      say('network-hint', `${data.ok} / ${data.tested} 个来源连得通（出口 ${data.via}）${recs ? ' · 建议：' + recs : ''}`, data.ok ? 'ok' : 'bad');
    } catch (error) {
      list.innerHTML = '';
      say('network-hint', '体检失败：' + error.message, 'bad');
    }
  }

  async function saveNetwork() {
    try {
      const mode = $('network-mode') ? $('network-mode').value : 'auto';
      const response = await fetch('/api/network', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ mode, proxy: $('network-proxy').value.trim(), auto: mode === 'auto' }),
      });
      const data = await response.json();
      if (!response.ok || data.ok === false) throw new Error(data.error || '保存失败');
      say('network-hint', `已保存模式：${$('network-mode') ? $('network-mode').selectedOptions[0].textContent : mode}`, 'ok');
      await networkProbe();
    } catch (error) {
      say('network-hint', '保存失败：' + error.message, 'bad');
    }
  }

  // ---- 账号与同步 ----
  let accountPoll = 0;
  let accountFlow = '';
  let accountChoices = {};

  function paintAccount(data) {
    const logged = data.logged_in;
    $('account-state').textContent = logged ? '已绑定' : '未绑定';
    $('account-state').dataset.ok = logged ? '1' : '0';
    $('account-login').textContent = logged
      ? `${data.provider === 'github' ? 'GitHub' : data.provider === 'gitlab' ? 'GitLab' : 'WebDAV'} · ${data.login || data.webdav_user || '已连接'}`
      : '还没有绑定账号';
    $('account-detail').textContent = logged
      ? (data.provider === 'webdav' ? data.webdav_url : (data.gist_id || data.snippet_id ? '云端同步文件已建立' : '登录后先上传一次'))
      : '登录后可在手机、电脑之间合并进度';
    $('account-avatar').textContent = logged && data.avatar ? '' : '漫';
    $('account-avatar').style.backgroundImage = logged && data.avatar ? `url("${data.avatar}")` : '';
    $('account-push').disabled = !logged;
    $('account-pull').disabled = !logged;
    $('account-auto').checked = Boolean(data.auto);
    const last = data.last_sync ? new Date(data.last_sync * 1000).toLocaleString('zh-CN') : '尚未同步';
    $('account-meta').textContent = (logged ? `上次同步：${last}${data.last_error ? ' · ' + data.last_error : ''}` : '')
      + (data.fingerprint ? ` · 设备 ${data.device_id || ''} · 同步指纹 ${data.fingerprint}` : '');
    const peersBox = $('account-peers');
    if (peersBox) {
      const peers = data.peers || [];
      if (!peers.length) {
        peersBox.innerHTML = '<span class="quiet-text">还没有配对设备；生成二维码让对方扫码或填配对码。</span>';
      } else {
        peersBox.innerHTML = peers.map(peer => `<div class="account-peer"><span>${peer.url || ''}</span><b>设备 ${peer.device_id || '—'} · 指纹 ${peer.fingerprint || '—'}</b></div>`).join('');
      }
    }
  }

  function renderConflicts(list) {
    const box = $('account-conflicts');
    if (!box) return;
    if (!list || !list.length) {
      box.hidden = true;
      box.replaceChildren();
      return;
    }
    box.hidden = false;
    box.replaceChildren();
    const head = document.createElement('div');
    head.className = 'conflict-head';
    head.innerHTML = `<strong>同步冲突 ${list.length} 处</strong><small>已自动备份并保留本机未选中的数据；逐条选择本机或云端后重新合并。</small>`;
    box.append(head);
    for (const item of list) {
      const row = document.createElement('div');
      row.className = 'conflict-row';
      const title = document.createElement('div');
      title.className = 'conflict-title';
      const localLabel = item.local_ts ? `本机 ${new Date(item.local_ts * 1000).toLocaleString('zh-CN')}` : '本机';
      const remoteLabel = item.remote_ts ? `云端 ${new Date(item.remote_ts * 1000).toLocaleString('zh-CN')}` : '云端';
      title.textContent = `${item.kind || '数据'} · ${item.label || item.id}`;
      const actions = document.createElement('div');
      actions.className = 'conflict-actions';
      for (const side of ['local', 'remote']) {
        const button = element('button', 'quiet', side === 'local' ? `选${localLabel}` : `选${remoteLabel}`);
        button.type = 'button';
        if (accountChoices[item.id] === side) button.disabled = true;
        button.addEventListener('click', () => resolveConflict(item.id, side));
        actions.append(button);
      }
      row.append(title, actions);
      box.append(row);
    }
  }

  async function resolveConflict(cid, side) {
    accountChoices[cid] = side;
    say('account-sync-hint', '正在按你的选择重新合并冲突 …');
    try {
      const response = await fetch('/api/account/conflicts/resolve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ choices: accountChoices }),
      });
      const data = await response.json();
      if (!response.ok || data.ok === false) throw new Error(data.error || '裁决失败');
      renderConflicts(data.conflicts || []);
      if (!(data.conflicts || []).length) accountChoices = {};
      say('account-sync-hint', (data.conflicts || []).length
        ? `已应用选择，还剩 ${data.conflicts.length} 处冲突`
        : '冲突已全部裁决并合并，本机数据已自动备份', 'ok');
      await loadAccount();
    } catch (error) {
      say('account-sync-hint', error.message, 'bad');
    }
  }

  async function generatePairing() {
    say('pairing-hint', '正在生成本机配对码与二维码 …');
    try {
      const response = await fetch('/api/account/pairing', { headers: { 'X-Mangjuan': 'reader' } });
      const data = await response.json();
      if (!response.ok || data.ok === false) throw new Error(data.error || '生成失败');
      $('pairing-box').hidden = false;
      $('pairing-qr').innerHTML = data.qr_svg || '';
      $('pairing-code').textContent = data.pairing_code || '';
      $('pairing-fingerprint').textContent = `指纹 ${data.fingerprint || ''} · 设备 ${data.device_id || ''} · ${(data.lan_urls || []).join(' / ')}`;
      $('pairing-payload').value = data.qr_payload || '';
      say('pairing-hint', '配对码已生成：另一台设备在同一局域网输入配对码或粘贴载荷即可；请勿外传', 'ok');
    } catch (error) {
      say('pairing-hint', error.message, 'bad');
    }
  }

  async function connectPairing() {
    const raw = $('pair-join').value.trim();
    if (!raw) { say('pair-hint', '先粘贴配对码或 mjpair:// 载荷', 'bad'); return; }
    say('pair-hint', '正在验证对端设备 …');
    try {
      const body = raw.startsWith('mjpair://') ? { payload: raw } : { code: raw };
      const response = await fetch('/api/account/lan/pair', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify(body),
      });
      const data = await response.json();
      if (!response.ok || data.ok === false) throw new Error(data.error || '配对失败');
      $('pair-join').value = '';
      paintAccount(data.account || await (await fetch('/api/account', { headers: { 'X-Mangjuan': 'reader' } })).json());
      say('pair-hint', data.mode === 'lan' ? `已配对局域网设备 ${data.peer?.url || ''}` : '已接入同步密钥（只导入配对码）', 'ok');
    } catch (error) {
      say('pair-hint', error.message, 'bad');
    }
  }

  async function lanSync(direction) {
    say('pair-hint', direction === 'push' ? '正在把加密同步包推送到配对设备 …' : '正在从配对设备拉取并合并 …');
    try {
      const policy = $('account-conflict-policy')?.value || 'last_write_wins';
      const applySources = Boolean($('lan-apply-sources')?.checked);
      const response = await fetch('/api/account/lan/sync', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ direction, conflict_policy: policy, apply_sources: applySources }),
      });
      const data = await response.json();
      if (!response.ok || data.ok === false) throw new Error(data.error || '局域网同步失败');
      const summary = data.summary || {};
      if (data.conflicts) renderConflicts(data.conflicts);
      say('pair-hint', direction === 'push'
        ? '已推送加密同步包（对方会自动备份并合并）'
        : `已拉取合并 · 进度 ${summary.progress || 0} · 收藏 ${summary.favorites || 0}${(data.conflicts || []).length ? ` · 冲突 ${data.conflicts.length}` : ''}${direction === 'pull' ? (data.sources_applied ? ' · 已应用对端来源偏好' : ' · 保留本机来源偏好') : ''}`, 'ok');
      await loadAccount();
    } catch (error) {
      say('pair-hint', error.message, 'bad');
    }
  }

  async function restoreBackup() {
    if (!window.confirm('恢复最近一次同步前备份？当前数据会先自动备份。')) return;
    say('pairing-hint', '正在解密并恢复最近备份 …');
    try {
      const response = await fetch('/api/account/backups/restore', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: '{}',
      });
      const data = await response.json();
      if (!response.ok || data.ok === false) throw new Error(data.error || '恢复失败');
      say('pairing-hint', `已恢复备份，合并前已自动保存当前数据`, 'ok');
      await loadAccount();
    } catch (error) {
      say('pairing-hint', error.message, 'bad');
    }
  }

  async function loadAccount() {
    try {
      const response = await fetch('/api/account', { headers: { 'X-Mangjuan': 'reader' } });
      const data = await response.json();
      paintAccount(data);
      renderConflicts(data.pending_conflicts || []);
      if (data.provider === 'webdav') {
        $('account-webdav-url').value = data.webdav_url || '';
        $('account-webdav-user').value = data.webdav_user || '';
      }
    } catch (error) {
      say('account-sync-hint', '读取账号失败：' + error.message, 'bad');
    }
  }

  function stopAccountPoll() {
    clearInterval(accountPoll);
    accountPoll = 0;
    accountFlow = '';
    $('account-device').hidden = true;
  }

  async function pollAccount(flowId) {
    try {
      const response = await fetch('/api/account/device/poll', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ flow_id: flowId }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '轮询失败');
      if (data.state === 'ok') {
        stopAccountPoll();
        paintAccount(data.account);
        say('account-device-hint', '登录成功', 'ok');
        say('account-sync-hint', '已绑定 GitHub，可以上传或拉取', 'ok');
      } else if (data.state === 'pending') {
        say('account-device-hint', '等待 GitHub 授权…');
      } else {
        stopAccountPoll();
        say('account-device-hint', data.message || '登录失败', 'bad');
      }
    } catch (error) {
      say('account-device-hint', error.message, 'bad');
    }
  }

  async function startGithubLogin() {
    say('account-device-hint', '正在向 GitHub 申请设备码…');
    try {
      const response = await fetch('/api/account/device/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: '{}',
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '申请失败');
      accountFlow = data.flow_id;
      $('account-device').hidden = false;
      $('account-device-code').textContent = data.user_code;
      $('account-device-link').href = data.verification_uri || 'https://github.com/login/device';
      say('account-device-hint', `设备码 ${data.user_code}，5 秒后自动检查授权`);
      clearInterval(accountPoll);
      accountPoll = setInterval(() => pollAccount(accountFlow), Math.max(5, data.interval || 5) * 1000);
    } catch (error) {
      say('account-device-hint', error.message, 'bad');
    }
  }

  async function loginToken() {
    const token = $('account-token').value.trim();
    if (!token) { say('account-token-hint', '先填令牌', 'bad'); return; }
    say('account-token-hint', '正在验证…');
    try {
      const response = await fetch('/api/account/token', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ provider: $('account-token-provider').value, token }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '绑定失败');
      $('account-token').value = '';
      paintAccount(data.account);
      say('account-token-hint', '绑定成功', 'ok');
    } catch (error) {
      say('account-token-hint', error.message, 'bad');
    }
  }

  async function saveWebdav() {
    say('account-webdav-hint', '正在绑定…');
    try {
      const response = await fetch('/api/account/webdav', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ url: $('account-webdav-url').value.trim(),
          username: $('account-webdav-user').value.trim(),
          password: $('account-webdav-pass').value.trim() }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '绑定失败');
      $('account-webdav-pass').value = '';
      paintAccount(data.account);
      say('account-webdav-hint', 'WebDAV 已绑定，先上传一次', 'ok');
    } catch (error) {
      say('account-webdav-hint', error.message, 'bad');
    }
  }

  async function syncAccount(direction) {
    say('account-sync-hint', direction === 'pull' ? '正在拉取云端并解密 …' : '正在加密并上传本机…');
    try {
      const payload = { action: direction, apply_sources: Boolean($('account-apply-sources')?.checked) };
      if (direction === 'pull') {
        accountChoices = {};
        payload.choices = accountChoices;
        payload.conflict_policy = $('account-conflict-policy')?.value || 'last_write_wins';
      }
      const response = await fetch('/api/account/sync', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify(payload),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '同步失败');
      const summary = data.summary || {};
      const conflicts = data.conflicts || [];
      if (direction === 'pull') renderConflicts(conflicts);
      say('account-sync-hint', `${direction === 'pull' ? '已拉取并合并' : '已加密上传'} · 进度 ${summary.progress || 0} · 收藏 ${summary.favorites || 0} · 书签 ${summary.bookmarks || 0} · 批注 ${summary.notes || 0}`
        + (data.backup ? ' · 已自动备份本机' : '') + (conflicts.length ? ` · 冲突 ${conflicts.length} 处待选择` : '')
        + (direction === 'pull' ? (data.sources_applied ? ' · 已应用来源偏好' : ' · 保留本机来源偏好') : ''),
        conflicts.length ? '' : 'ok');
      await loadAccount();
    } catch (error) {
      say('account-sync-hint', error.message, 'bad');
    }
  }

  async function toggleAuto() {
    try {
      await fetch('/api/account/auto', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify({ auto: $('account-auto').checked }),
      });
    } catch (error) {
      say('account-sync-hint', error.message, 'bad');
    }
  }

  $('account-github').addEventListener('click', startGithubLogin);
  $('account-device-copy').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($('account-device-code').textContent); say('account-device-hint', '已复制设备码', 'ok'); }
    catch (error) { say('account-device-hint', '复制失败，请手动选择', 'bad'); }
  });
  $('account-device-cancel').addEventListener('click', stopAccountPoll);
  $('account-token-login').addEventListener('click', loginToken);
  $('account-webdav-save').addEventListener('click', saveWebdav);
  $('account-push').addEventListener('click', () => syncAccount('push'));
  $('account-pull').addEventListener('click', () => syncAccount('pull'));
  $('account-auto').addEventListener('change', toggleAuto);
  $('personal-glass').addEventListener('input', () => {
    $('personal-glass-value').textContent = $('personal-glass').value;
  });
  $('personal-accent')?.addEventListener('change', () => { window.MjAchievements?.record?.('theme'); appearancePreview(); });
  $('personal-font')?.addEventListener('change', () => { window.MjAchievements?.record?.('font'); appearancePreview(); });
  function appearancePreview() {
    $('personal-eye-warmth-value').textContent = $('personal-eye-warmth').value;
    window.MjAppearance?.fromPersonal?.({
      accent: $('personal-accent').value,
      custom_accent: $('personal-custom-accent').value,
      font: $('personal-font').value,
      radius: $('personal-radius').value,
      font_scale: Number($('personal-font-scale').value),
      contrast: $('personal-contrast').checked ? 'high' : 'normal',
      reduce_motion: $('personal-reduce-motion').checked,
      eye_care: $('personal-eye-care').checked,
      eye_warmth: Number($('personal-eye-warmth').value),
    });
    markDirty();
  }
  $('personal-custom-accent').addEventListener('input', () => {
    $('personal-accent').value = 'custom';
    window.MjAchievements?.record?.('theme');
    appearancePreview();
  });
  for (const id of ['personal-font-scale', 'personal-radius', 'personal-contrast', 'personal-reduce-motion', 'personal-eye-care']) {
    $(id).addEventListener('change', appearancePreview);
  }
  $('personal-eye-warmth').addEventListener('input', appearancePreview);

  $('reader-brightness').addEventListener('input', () => {
    $('read-brightness').textContent = $('reader-brightness').value;
  });
  $('reader-gap').addEventListener('input', () => {
    $('read-gap').textContent = $('reader-gap').value;
  });
  $('translate-provider').addEventListener('change', () => {
    const host = $('translate-host');
    if ($('translate-provider').value === 'mtu') {
      if (!host.value.trim() || /:11434\/?$/.test(host.value.trim())) {
        host.value = 'http://127.0.0.1:8000';
      }
      const model = $('translate-model');
      if (!model.value.trim() || /^qwen3-vl:4b(?:-instruct)?$/.test(model.value.trim())) {
        model.value = 'openai';
      }
    }
    syncProviderFields();
  });
  $('translate-model-preset')?.addEventListener('change', () => {
    $('translate-model').value = $('translate-model-preset').value;
    renderModelPresets();
  });
  $('translate-model-pref')?.addEventListener('change', () => {
    applyModelPreference();
    refreshRecommendation();
  });
  $('translate-model')?.addEventListener('input', renderModelPresets);
  $('download-models').addEventListener('click', downloadModels);
  $('checkpoints-clear-finished')?.addEventListener('click', clearFinishedCheckpoints);
  $('translate-glossary-save')?.addEventListener('click', saveGlossary);
  $('translate-key-clear')?.addEventListener('click', clearApiKey);
  $('save').addEventListener('click', save);
  $('reset-settings')?.addEventListener('click', resetDefaults);
  document.querySelectorAll('.settings-shell input, .settings-shell select').forEach(node => {
    node.addEventListener('input', markDirty);
    node.addEventListener('change', markDirty);
  });
  $('probe').addEventListener('click', probe);
  $('check-update').addEventListener('click', checkUpdate);
  $('ask-notifications').addEventListener('click', askNotifications);
  $('diag-refresh').addEventListener('click', refreshDiagnostics);
  $('publish-update').addEventListener('click', publishUpdate);
  $('network-proxy').addEventListener('change', saveNetwork);
  $('network-auto').addEventListener('change', saveNetwork);
  $('network-mode')?.addEventListener('change', saveNetwork);
  $('network-suggest')?.addEventListener('click', networkSuggest);
  $('pairing-generate')?.addEventListener('click', generatePairing);
  $('pairing-copy')?.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($('pairing-code').textContent.trim()); say('pairing-hint', '已复制配对码', 'ok'); }
    catch (error) { say('pairing-hint', '复制失败，请手动选择配对码', 'bad'); }
  });
  $('pair-connect')?.addEventListener('click', connectPairing);
  $('lan-push')?.addEventListener('click', () => lanSync('push'));
  $('lan-pull')?.addEventListener('click', () => lanSync('pull'));
  $('account-restore')?.addEventListener('click', restoreBackup);
  $('network-probe').addEventListener('click', networkProbe);
  $('network-scan').addEventListener('click', networkScan);
  $('v2ray-detect').addEventListener('click', detectV2ray);
  $('v2ray-diagnose').addEventListener('click', v2rayDiagnose);
  document.querySelectorAll('[data-v2ray-port]').forEach(node => node.addEventListener('click', async () => {
    const port = node.dataset.v2rayPort;
    $('network-proxy').value = (port === '10808' ? 'socks5' : 'http') + '://127.0.0.1:' + port;
    $('network-auto').checked = false;
    markDirty();
    await saveNetwork();
  }));
  async function loadMeSummary() {
    const node = document.querySelector('#me-summary');
    if (!node) return;
    try {
      const response = await fetch('/api/me', { cache: 'no-store' });
      if (!response.ok) throw new Error('HTTP ' + response.status);
      const data = await response.json();
      const stats = data.stats || {};
      node.textContent = `搜索 ${stats.searches || 0} · 阅读 ${stats.reads || 0} · 收藏 ${stats.favorite_count || 0} · 书架 ${stats.progress_count || 0}`;
    } catch {
      node.textContent = '阅读数据暂时不可用，打卡与勋章仍可正常使用。';
    }
  }

  function paintStorage(data) {
    if (!data) return;
    const active = Boolean(data.active);
    $('storage-state').textContent = active ? 'SQLite 已启用' : (data.migrated ? '已迁移但未启用' : '使用 JSON 存储');
    $('storage-state').dataset.ok = active ? '1' : '0';
    const backups = data.backups || [];
    const when = data.migrated_at ? new Date(data.migrated_at * 1000).toLocaleString() : '—';
    $('storage-meta').textContent = `数据库：${data.db_path || '—'} · ${Math.round((data.db_size || 0) / 1024)} KB · 迁移时间 ${when} · 备份 ${backups.length} 份 · 结构 v${data.schema_version || 1}${data.integrity ? ' · 完整性 ' + data.integrity : ''}`;
    const counts = data.counts || {};
    const labels = { works: '作品', editions: '版本', sources: '来源', chapters: '章节', progress: '进度', favorites: '收藏', bookmarks: '书签', achievement_events: '成就记录', search_history: '搜索历史', reader_notes: '笔记', settings: '设置' };
    const box = $('storage-counts');
    box.replaceChildren();
    Object.entries(labels).forEach(([key, label]) => {
      const pill = element('span', 'storage-pill', `${label} ${counts[key] || 0}`);
      box.appendChild(pill);
    });
    $('storage-migrate').disabled = active;
    $('storage-rollback').disabled = !data.db_exists && !active;
  }

  async function loadStorage() {
    try {
      const response = await fetch('/api/storage', { headers: { 'X-Mangjuan': 'reader' }, cache: 'no-store' });
      if (!response.ok) throw new Error('HTTP ' + response.status);
      paintStorage(await response.json());
    } catch (error) {
      $('storage-state').textContent = '状态不可用';
      say('storage-hint', '读取数据中枢状态失败：' + error.message, 'bad');
    }
  }

  async function storageAction(path, okText) {
    const button = path.endsWith('migrate') ? $('storage-migrate') : $('storage-rollback');
    button.disabled = true;
    say('storage-hint', '正在处理，请稍候 …');
    try {
      const response = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' }, body: '{}' });
      const data = await response.json();
      if (!response.ok || data.error) throw new Error(data.error || ('HTTP ' + response.status));
      say('storage-hint', okText + (data.backup ? `（备份 ${data.backup}）` : ''), 'ok');
      await loadStorage();
    } catch (error) {
      say('storage-hint', '操作失败：' + error.message, 'bad');
      button.disabled = false;
    }
  }

  $('storage-migrate')?.addEventListener('click', () => storageAction('/api/storage/migrate', '已迁移到 SQLite'));
  $('storage-rollback')?.addEventListener('click', () => storageAction('/api/storage/rollback', '已回滚到迁移前'));
  $('storage-refresh')?.addEventListener('click', loadStorage);

  async function exportStorage() {
    const button = $('storage-export');
    if (button) button.disabled = true;
    say('storage-hint', '正在生成数据包 …');
    try {
      const passphrase = ($('storage-passphrase')?.value || '').trim();
      const headers = { 'X-Mangjuan': 'reader' };
      if (passphrase) headers['X-Mangjuan-Passphrase'] = passphrase;
      const response = await fetch('/api/storage/export', { headers, cache: 'no-store' });
      const data = await response.json();
      if (!response.ok || data.error) throw new Error(data.error || ('HTTP ' + response.status));
      const bundle = data.bundle || {};
      const manifest = bundle.manifest || {};
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' });
      const link = document.createElement('a');
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
      link.href = URL.createObjectURL(blob);
      link.download = `mangjuan-hub-${stamp}.json`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 3000);
      const signed = manifest.signature?.algorithm === 'hmac-sha256';
      const verified = signed ? '（HMAC-SHA256 签名）' : manifest.payload ? '（含 SHA-256 校验）' : '';
      if (signed) $('storage-passphrase').value = '';
      say('storage-hint', `已导出数据包${verified}`, 'ok');
    } catch (error) {
      say('storage-hint', '导出失败：' + error.message, 'bad');
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function importStorageFile(file) {
    if (!file) return;
    const button = $('storage-import');
    if (button) button.disabled = true;
    say('storage-hint', '正在校验并导入数据包 …');
    try {
      let parsed;
      try {
        parsed = JSON.parse(await file.text());
      } catch {
        throw new Error('仅支持漫卷 JSON 数据包（ZIP 请通过 API 导入）');
      }
      const passphrase = ($('storage-passphrase')?.value || '').trim();
      const policy = $('storage-conflict-policy')?.value || 'last_write_wins';
      const payload = { bundle: parsed, merge: true, conflict_policy: policy,
        apply_sources: Boolean($('storage-apply-sources')?.checked) };
      if (passphrase) payload.passphrase = passphrase;
      const response = await fetch('/api/storage/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mangjuan': 'reader' },
        body: JSON.stringify(payload),
      });
      const data = await response.json();
      if (!response.ok || data.ok === false) throw new Error(data.error || ('HTTP ' + response.status));
      const counts = ['progress', 'favorites', 'history', 'bookmarks'].map(key => `${key} ${data[key] ?? 0}`).join(' · ');
      const policyLabel = { last_write_wins: '最后写入优先', prefer_local: '保留本机', prefer_remote: '采用数据包' }[data.conflict_policy || policy] || policy;
      const sourceNote = data.sources_applied ? ' · 已应用来源偏好' : ' · 保留本机来源偏好';
      say('storage-hint', `导入完成：${counts}（冲突 ${(data.conflicts || []).length} 项 · ${policyLabel}${sourceNote}）`, 'ok');
      await loadStorage();
    } catch (error) {
      say('storage-hint', '导入失败：' + error.message, 'bad');
    } finally {
      if (button) button.disabled = false;
      const input = $('storage-import-file');
      if (input) input.value = '';
    }
  }

  $('storage-export')?.addEventListener('click', exportStorage);
  $('storage-import')?.addEventListener('click', () => $('storage-import-file')?.click());
  $('storage-import-file')?.addEventListener('change', event => importStorageFile(event.target.files?.[0]));

  const prefSelect = $('translate-model-pref');
  if (prefSelect) prefSelect.value = local('translate-model-pref') || 'auto';
  load().then(networkProbe);
  loadGlossary();
  loadStorage();
  loadMeSummary();
  if (location.hash) {
    const target = document.querySelector(location.hash);
    let group = target?.closest('details');
    while (group) {
      group.open = true;
      group = group.parentElement?.closest('details');
    }
    target?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }
  refreshDiagnostics();
  loadAccount();
})();




