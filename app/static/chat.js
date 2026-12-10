// Виджет чата. Два режима: public (история только в браузере) и case (история хранится в деле на сервере).
// Весь текст выводится через textContent, поэтому HTML из ответов не исполняется.
(function () {
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";

  function addMsg(log, role, text) {
    var div = document.createElement("div");
    div.className = "msg msg-" + role;
    div.textContent = text;
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
  }

  function post(url, body) {
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify(body),
    }).then(function (r) {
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

    if (mode === "public" && box.dataset.greeting) {
      addMsg(log, "assistant", box.dataset.greeting);
    }
    log.scrollTop = log.scrollHeight;

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var text = input.value.trim();
      if (!text) return;
      input.value = "";
      addMsg(log, "user", text);
      button.disabled = true;

      var request;
      if (mode === "public") {
        history.push({ role: "user", content: text });
        request = post(box.dataset.endpoint, { messages: history.slice(-10) });
      } else {
        request = post(box.dataset.endpoint, { message: text });
      }
      request
        .then(function (data) {
          addMsg(log, "assistant", data.reply);
          if (mode === "public") history.push({ role: "assistant", content: data.reply });
        })
        .catch(function () { addMsg(log, "assistant", box.dataset.error); })
        .then(function () { button.disabled = false; input.focus(); });
    });
  });

  // ширина индикатора готовности (без inline-стилей из-за CSP)
  document.querySelectorAll(".progress-bar[data-percent]").forEach(function (el) {
    el.style.width = el.dataset.percent + "%";
  });
})();
