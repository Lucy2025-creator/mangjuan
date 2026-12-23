/* 4.1 全站外观状态：任何页面启动时从 localStorage 立即还原主题色/字号/圆角/护眼/无障碍。 */
(() => {
  if (window.MjAppearance) return;
  const KEY = 'mangjuan:appearance';
  const DEFAULTS = {
    accent: 'mint', customAccent: '#6ef2c4', font: 'sans',
    radius: 'standard', fontScale: 1, contrast: 'normal',
    reduceMotion: false, eyeCare: false, eyeWarmth: 45,
  };
  const ACCENTS = new Set(['mint', 'aurora', 'violet', 'rose', 'amber', 'ocean', 'forest', 'lavender', 'sunset', 'copper', 'mono', 'molten', 'custom']);
  const FONTS = new Set(['sans', 'serif', 'rounded', 'kai', 'mono', 'hand']);
  const RADII = new Set(['small', 'standard', 'large']);
  const SCALES = [1, 1.1, 1.2, 1.3];

  function hexToRgba(hex, alpha) {
    const value = String(hex || '').trim();
    const match = /^#?([0-9a-f]{6})$/i.exec(value);
    if (!match) return `rgba(110,242,196,${alpha})`;
    const raw = parseInt(match[1], 16);
    return `rgba(${(raw >> 16) & 255},${(raw >> 8) & 255},${raw & 255},${alpha})`;
  }
  function normalize(raw) {
    const input = raw && typeof raw === 'object' ? raw : {};
    const accent = ACCENTS.has(input.accent) ? input.accent : DEFAULTS.accent;
    const custom = /^#[0-9a-f]{6}$/i.test(String(input.customAccent || '')) ? String(input.customAccent).toLowerCase() : DEFAULTS.customAccent;
    const scale = Number(input.fontScale);
    return {
      accent,
      customAccent: custom,
      font: FONTS.has(input.font) ? input.font : DEFAULTS.font,
      radius: RADII.has(input.radius) ? input.radius : DEFAULTS.radius,
      fontScale: SCALES.includes(scale) ? scale : DEFAULTS.fontScale,
      contrast: input.contrast === 'high' ? 'high' : 'normal',
      reduceMotion: Boolean(input.reduceMotion),
      eyeCare: Boolean(input.eyeCare),
      eyeWarmth: Math.max(0, Math.min(100, Number.isFinite(Number(input.eyeWarmth)) ? Number(input.eyeWarmth) : DEFAULTS.eyeWarmth)),
    };
  }
  function read() {
    try { return normalize(JSON.parse(localStorage.getItem(KEY) || '{}')); }
    catch { return normalize({}); }
  }
  function paint(value) {
    const root = document.documentElement;
    const data = normalize(value);
    root.dataset.accent = data.accent;
    root.dataset.mjFont = data.font;
    root.dataset.mjRadius = data.radius;
    root.dataset.mjContrast = data.contrast;
    root.dataset.mjMotion = data.reduceMotion ? 'reduce' : 'full';
    root.dataset.mjEye = data.eyeCare ? '1' : '0';
    root.dataset.mjFontScale = data.fontScale === 1 ? '1' : 'scaled';
    root.style.setProperty('--custom-accent', data.customAccent);
    root.style.setProperty('--custom-accent-soft', hexToRgba(data.customAccent, .14));
    root.style.setProperty('--mj-font-scale', String(data.fontScale));
    root.style.setProperty('--mj-eye-veil', String(0.03 + data.eyeWarmth / 100 * 0.13));
    root.style.setProperty('--mj-eye-warmth', String(0.2 + data.eyeWarmth / 100 * 0.7));
    if (data.accent === 'custom') {
      root.style.setProperty('--accent', data.customAccent);
      root.style.setProperty('--accent-soft', hexToRgba(data.customAccent, .14));
    } else {
      root.style.removeProperty('--accent');
      root.style.removeProperty('--accent-soft');
    }
    return data;
  }
  function apply(value) {
    const data = paint(value);
    try { localStorage.setItem(KEY, JSON.stringify(data)); } catch { /* 存储不可用时仍然应用本次样式 */ }
    return data;
  }
  function fromPersonal(personal) {
    const pe = personal || {};
    const current = read();
    return apply({
      accent: pe.accent,
      customAccent: pe.custom_accent || current.customAccent,
      font: pe.font || current.font,
      radius: pe.radius || current.radius,
      fontScale: pe.font_scale ?? current.fontScale,
      contrast: pe.contrast === 'high' ? 'high' : 'normal',
      reduceMotion: Boolean(pe.reduce_motion),
      eyeCare: Boolean(pe.eye_care),
      eyeWarmth: pe.eye_warmth ?? current.eyeWarmth,
    });
  }
  function applyStored() { return paint(read()); }

  window.MjAppearance = { KEY, DEFAULTS, normalize, read, apply, paint, applyStored, fromPersonal, hexToRgba };
  applyStored();
})();