// Préférences locales de l'appareil (pas les données métier : celles-ci sont dans le cloud)
const K = 'gls-mep:'
export const prefs = {
  get(k, def) { try { const v = localStorage.getItem(K + k); return v === null ? def : JSON.parse(v) } catch { return def } },
  set(k, v) { try { localStorage.setItem(K + k, JSON.stringify(v)) } catch {} },
  del(k) { try { localStorage.removeItem(K + k) } catch {} },
}

export function plateforme() {
  const ua = navigator.userAgent || ''
  const ios = /iPhone|iPad|iPod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
  const android = /Android/i.test(ua)
  const standalone = window.matchMedia?.('(display-mode: standalone)').matches || window.navigator.standalone === true
  return { ios, android, standalone, pushSupporte: 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window }
}
