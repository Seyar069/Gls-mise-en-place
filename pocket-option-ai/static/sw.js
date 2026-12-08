// Service Worker : affiche les notifications Web Push (même onglet fermé).
self.addEventListener("push", (event) => {
  let data = { title: "Signal", body: "" };
  try { data = event.data.json(); } catch (e) { data.body = event.data ? event.data.text() : ""; }
  event.waitUntil(self.registration.showNotification(data.title, { body: data.body, tag: data.title }));
});
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(clients.matchAll({ type: "window" }).then((list) => {
    if (list.length) return list[0].focus();
    return clients.openWindow("/");
  }));
});
