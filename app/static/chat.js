// Чаты на страницах. Режимы:
//   public — история только в браузере;
//   case   — чат дела у клиента: ИИ-помощник, сотрудник, уведомления и файлы, хранится на сервере;
//   staff  — тот же чат дела в панели сотрудника.
// Весь текст выводится через textContent, поэтому HTML из сообщений не исполняется.
(function () {
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";

  // Внутренние ссылки вида /visa/india делаем кликабельными. Только пути этого сайта.
  var LINK_RE = /(\/(?:visa|consular|documents|insurance|prices|order|cabinet|register)(?:\/[a-z0-9-]+)*(?:\?[a-z]+=[a-z0-9-]+)?)/g;

  function appendText(div, text) {
    var parts = String(text).split(LINK_RE);
    for (var i = 0; i < parts.length; i++) {
      if (i % 2 === 1) {
        var a = document.createElement("a");
        a.href = parts[i];
        a.textContent = location.host + parts[i];
        div.appendChild(a);
      } else if (parts[i]) {
        div.appendChild(document.createTextNode(parts[i]));
      }
    }
  }

  function addMsg(log, role, text, extra) {
    extra = extra || {};
    var div = document.createElement("div");
    div.className = "msg msg-" + role;
    if (extra.id) div.dataset.id = extra.id;
    if (role === "staff" && extra.who) {
      var who = document.createElement("span");
      who.className = "msg-who";
      who.textContent = extra.who;
      div.appendChild(who);
    }
    // сообщение «📎 имя файла» показываем одной ссылкой
    if (!(extra.doc && text === "📎 " + extra.doc.name)) appendText(div, text);
    if (extra.doc && /^\/(cases|admin\/cases)\//.test(extra.doc.url)) {
      var d = document.createElement("a");
      d.className = "msg-doc";
      d.href = extra.doc.url;
      d.textContent = "📎 " + extra.doc.name;
      div.appendChild(d);
    }
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
  }

  function send(url, body, isForm) {
    var opts = { method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": csrf } };
    if (isForm) opts.body = body;
    else { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    return fetch(url, opts).then(function (r) {
      if (!r.ok) throw new Error("http " + r.status);
      return r.json();
    });
  }

  document.querySelectorAll(".chat[data-mode]").forEach(function (box) {
    var mode = box.dataset.mode;
    var log = box.querySelector(".chat-log");
    var form = box.querySelector(".chat-form");
    var input = form.querySelector("input");
    var button = form.querySelector("button");
    var history = [];
    log.scrollTop = log.scrollHeight;

    if (mode === "public") {
      if (box.dataset.greeting) addMsg(log, "assistant", box.dataset.greeting);
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var text = input.value.trim();
        if (!text) return;
        input.value = "";
        addMsg(log, "user", text);
        button.disabled = true;
        history.push({ role: "user", content: text });
        send(box.dataset.endpoint, { messages: history.slice(-10) })
          .then(function (data) { addMsg(log, "assistant", data.reply); history.push({ role: "assistant", content: data.reply }); })
          .catch(function () { addMsg(log, "assistant", box.dataset.error); })
          .then(function () { button.disabled = false; input.focus(); });
      });
      return;
    }

    // ---- чат дела (клиент и сотрудник) ----
    var last = parseInt(box.dataset.last || "0", 10) || 0;
    var state = box.querySelector(".chat-state");
    var handoff = box.querySelector(".chat-handoff");
    var timer = null;

    function apply(data) {
      (data.messages || []).forEach(function (m) {
        if (m.id <= last) return;
        last = m.id;
        addMsg(log, m.role, m.text, { id: m.id, doc: m.doc, who: m.author || box.dataset.staffLabel });
      });
      if (state) state.textContent = data.with_staff ? state.dataset.staffmode : state.dataset.bot;
      if (handoff) { handoff.hidden = !!data.with_staff; handoff.disabled = false; }
    }

    function poll() {
      fetch(box.dataset.endpoint + "?after=" + last, { credentials: "same-origin" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) { if (data) apply(data); })
        .catch(function () {})
        .then(schedule);
    }
    function schedule() {
      clearTimeout(timer);
      timer = setTimeout(poll, document.hidden ? 30000 : 6000);
    }
    document.addEventListener("visibilitychange", function () { if (!document.hidden) poll(); });
    schedule();

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var text = input.value.trim();
      if (!text) return;
      input.value = "";
      button.disabled = true;
      send(box.dataset.endpoint, { message: text, after: last })
        .then(apply)
        .catch(function () { addMsg(log, "system", box.dataset.error); })
        .then(function () { button.disabled = false; input.focus(); });
    });

    if (handoff) {
      handoff.addEventListener("click", function () {
        handoff.disabled = true;
        send(handoff.dataset.endpoint, {}).then(poll).catch(function () { handoff.disabled = false; });
      });
    }

    // файл из чата: сохраняется в деле, итог проверки приходит сообщением
    var fileForm = box.querySelector(".chat-file");
    if (fileForm) {
      var fileInput = fileForm.querySelector("input[type=file]");
      fileInput.addEventListener("change", function () {
        if (!fileInput.files.length) return;
        var fd = new FormData(fileForm);
        addMsg(log, "system", box.dataset.sending);
        var note = log.lastChild;
        send(fileForm.dataset.endpoint, fd, true)
          .then(function () { note.remove(); poll(); })
          .catch(function () { note.textContent = box.dataset.fileError; })
          .then(function () { fileInput.value = ""; });
      });
    }
  });

  // ширина индикатора готовности (без inline-стилей из-за CSP)
  document.querySelectorAll(".progress-bar[data-percent]").forEach(function (el) {
    el.style.width = el.dataset.percent + "%";
  });
})();
