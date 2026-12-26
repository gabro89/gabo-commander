/* Gabo Commander – fordítások / translations
   One file for each language: lang-XX.js here, gabo/lang/XX.py on the server. How to add one: docs/TRANSLATING.md */
'use strict';

const LANGS = {};      // code: name of the language, in the order of the menu
const I18N = {};       // code: { key: text }

function pickLang(serverDefault) {
  let l = null;
  try { l = JSON.parse(localStorage.getItem('gc.lang')); } catch (e) { /* privát mód / private mode */ }
  if (I18N[l]) return l;
  if (I18N[serverDefault]) return serverDefault;
  const l2 = (navigator.language || '').slice(0, 2).toLowerCase();
  return I18N[l2] ? l2 : 'en';
}

let LANG = 'en';       // app.js állítja be, amikor már minden nyelv betöltődött

/* t('key', arg0, arg1…) – a {0}, {1} helyére az argumentumok kerülnek; a függvény értékű kulcsok többes számot kezelnek */
function t(key, ...args) {
  let s = I18N[LANG] && I18N[LANG][key];
  if (s == null) s = I18N.en[key] != null ? I18N.en[key] : key;
  if (typeof s === 'function') return s(...args);
  return args.length ? s.replace(/\{(\d+)\}/g, (m, i) => (args[i] != null ? args[i] : '')) : s;
}

function applyI18n(root = document) {
  document.documentElement.lang = LANG;
  for (const el of root.querySelectorAll('[data-i18n]')) el.textContent = t(el.dataset.i18n);
  for (const el of root.querySelectorAll('[data-i18n-title]')) el.title = t(el.dataset.i18nTitle);
}
