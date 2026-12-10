// Панель сотрудников: счётчик ожидающих чатов в меню и живое обновление открытого диалога.
(function () {
  var badge = document.querySelector("[data-inbox-count]");
  function count() {
    fetch("/admin/inbox/count", { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data || !badge) return;
        badge.textContent = data.waiting;
        badge.hidden = !data.waiting;
      })
      .catch(function () {});
  }
  if (badge) { count(); setInterval(count, 15000); }

  var log = document.getElementById("conv-log");
  if (log) {
    var last = parseInt(log.dataset.last || "0", 10);
    var labels = { operator: log.dataset.labelOperator, bot: log.dataset.labelBot };
    log.scrollTop = log.scrollHeight;
    setInterval(function () {
      fetch(log.dataset.poll + "?after=" + last, { credentials: "same-origin" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          if (!data) return;
          data.messages.forEach(function (m) {
            if (m.id <= last) return;
            last = m.id;
            var div = document.createElement("div");
            div.className = "msg msg-" + m.role;
            if (labels[m.role]) {
              var by = document.createElement("small");
              by.className = "msg-by";
              by.textContent = labels[m.role];
              div.appendChild(by);
            }
            div.appendChild(document.createTextNode(m.body));
            log.appendChild(div);
            log.scrollTop = log.scrollHeight;
          });
        })
        .catch(function () {});
    }, 4000);
  }

  // На списке чатов просто обновляем страницу раз в 20 секунд
  if (document.querySelector("[data-inbox-list]")) setTimeout(function () { location.reload(); }, 20000);

  // Enter отправляет ответ, Shift+Enter — новая строка
  var reply = document.querySelector("#reply textarea");
  if (reply) reply.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); if (reply.value.trim()) reply.form.submit(); }
  });
})();

// Экран «Подача»: копирование значения поля в буфер обмена
(function () {
  "use strict";
  document.querySelectorAll("[data-copy]").forEach(function (b) {
    b.addEventListener("click", function () {
      var label = b.textContent;
      navigator.clipboard.writeText(b.dataset.copy).then(function () {
        b.textContent = b.dataset.done || "✓";
        setTimeout(function () { b.textContent = label; }, 1200);
      });
    });
  });
})();
