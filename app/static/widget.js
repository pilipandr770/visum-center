// Плавающий чат на всех страницах сайта. Переписка хранится на сервере (одна на браузер, после входа — на аккаунт),
// поэтому ответ сотрудника приходит сюда же. Текст выводится только через textContent.
(function () {
  var box = document.getElementById("cw");
  if (!box) return;
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  var toggle = document.querySelector(".dock-chat");
  var dot = document.querySelector(".dock-dot");
  var log = box.querySelector(".cw-log");
  var form = box.querySelector(".cw-form");
  var input = form.querySelector("input");
  var sendBtn = form.querySelector("button");
  var human = box.querySelector(".cw-human");
  var stateEl = box.querySelector(".cw-state");
  var d = box.dataset;
  var LINK_RE = /(\/(?:visa|consular|documents|insurance|prices|order|cabinet|register|login)(?:\/[a-z0-9-]+)*(?:\?[a-z]+=[a-z0-9-]+)?)/g;
  var lastId = 0, status = "bot", loaded = false, timer = null, seen = {};

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text) e.textContent = text;
    return e;
  }

  function render(role, text, id) {
    if (id) { if (seen[id]) return; seen[id] = true; if (id > lastId) lastId = id; }
    var cls = role === "client" ? "user" : role;
    var div = el("div", "msg msg-" + cls);
    if (role === "operator") div.appendChild(el("small", "msg-by", d.staff));
    var parts = String(text).split(LINK_RE);
    for (var i = 0; i < parts.length; i++) {
      if (i % 2 === 1) {
        var a = el("a", "", location.host + parts[i]);
        a.href = parts[i];
        div.appendChild(a);
      } else if (parts[i]) {
        div.appendChild(document.createTextNode(parts[i]));
      }
    }
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
    return div;
  }

  function setStatus(s) {
    status = s || "bot";
    stateEl.textContent = d["state" + status.charAt(0).toUpperCase() + status.slice(1)] || "";
    human.hidden = status === "waiting" || status === "operator";
    box.classList.toggle("cw-live", status === "operator");
    schedule();
  }

  function apply(data, notify) {
    (data.messages || []).forEach(function (m) {
      render(m.role, m.body, m.id);
      if (notify && box.hidden && m.role !== "client") dot.hidden = false;
    });
    if (data.notice) render("bot", data.notice);
    if (data.status) setStatus(data.status);
  }

  function api(method, url, body) {
    var opt = { method: method, credentials: "same-origin", headers: { "X-CSRF-Token": csrf } };
    if (body) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    return fetch(url, opt).then(function (r) { if (!r.ok) throw new Error("http " + r.status); return r.json(); });
  }

  function load() {
    return api("GET", "/api/chat").then(function (data) {
      loaded = true;
      if (!data.messages || !data.messages.length) render("bot", d.greeting);
      apply(data, false);
    }).catch(function () {});
  }

  // Ждём сотрудника: опрашиваем часто, пока окно открыто, и редко, когда свёрнуто (для точки на кнопке)
  function schedule() {
    clearTimeout(timer);
    if (status !== "waiting" && status !== "operator") return;
    timer = setTimeout(poll, box.hidden ? 20000 : 4000);
  }

  function poll() {
    api("GET", "/api/chat?after=" + lastId).then(function (data) { apply(data, true); }).catch(schedule);
  }

  // На телефоне чат открывается на весь экран: прокрутку страницы блокируем, высоту подгоняем под клавиатуру.
  var mobile = window.matchMedia("(max-width: 640px)");
  var vv = window.visualViewport;
  function fit() {
    if (!vv || box.hidden || !mobile.matches) { box.style.removeProperty("--cw-h"); box.style.removeProperty("--cw-top"); return; }
    box.style.setProperty("--cw-h", vv.height + "px");
    box.style.setProperty("--cw-top", vv.offsetTop + "px");
    log.scrollTop = log.scrollHeight;
  }
  if (vv) { vv.addEventListener("resize", fit); vv.addEventListener("scroll", fit); }

  function open() {
    box.hidden = false;
    dot.hidden = true;
    toggle.setAttribute("aria-expanded", "true");
    document.documentElement.classList.toggle("cw-lock", mobile.matches);
    sessionStorage.setItem("cw-open", "1");
    fit();
    (loaded ? Promise.resolve() : load()).then(function () {
      schedule();
      log.scrollTop = log.scrollHeight;
      if (!mobile.matches) input.focus(); // на телефоне клавиатура не выскакивает сама
    });
  }

  function close() {
    box.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    document.documentElement.classList.remove("cw-lock");
    sessionStorage.removeItem("cw-open");
    fit();
    schedule();
  }

  toggle.addEventListener("click", function () { if (box.hidden) open(); else close(); });
  box.querySelector(".cw-close").addEventListener("click", close);
  document.querySelectorAll("[data-open-chat]").forEach(function (b) { b.addEventListener("click", open); });

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var text = input.value.trim();
    if (!text) return;
    input.value = "";
    var pending = render("client", text);
    pending.classList.add("msg-pending");
    sendBtn.disabled = true;
    api("POST", "/api/chat", { message: text })
      .then(function (data) {
        if ((data.messages || []).length) pending.remove();
        else pending.classList.remove("msg-pending");
        apply(data, false);
      })
      .catch(function () { pending.classList.remove("msg-pending"); render("system", d.error); })
      .then(function () { sendBtn.disabled = false; input.focus(); });
  });

  human.addEventListener("click", function () {
    human.disabled = true;
    api("POST", "/api/chat/handoff").then(function (data) { apply(data, false); })
      .catch(function () { render("system", d.error); })
      .then(function () { human.disabled = false; });
  });

  // Голосовое: запись в браузере, на сервере Whisper превращает её в текст. Аудио не хранится.
  var mic = box.querySelector(".cw-mic");
  if (mic && navigator.mediaDevices && window.MediaRecorder) {
    mic.hidden = false;
    var rec = null, chunks = [], stopTimer = null;
    mic.addEventListener("click", function () {
      if (rec && rec.state === "recording") { rec.stop(); return; }
      navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
        chunks = [];
        rec = new MediaRecorder(stream);
        rec.ondataavailable = function (e) { if (e.data.size) chunks.push(e.data); };
        rec.onstop = function () {
          clearTimeout(stopTimer);
          stream.getTracks().forEach(function (t) { t.stop(); });
          mic.classList.remove("cw-rec");
          input.placeholder = input.dataset.ph;
          var blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
          if (!blob.size) return;
          var fd = new FormData();
          fd.append("audio", blob, (rec.mimeType || "").indexOf("mp4") >= 0 ? "voice.m4a" : "voice.webm");
          mic.disabled = true;
          fetch("/api/chat/voice", { method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": csrf }, body: fd })
            .then(function (r) { if (!r.ok) throw new Error("http " + r.status); return r.json(); })
            .then(function (data) { apply(data, false); })
            .catch(function () { render("system", mic.dataset.error); })
            .then(function () { mic.disabled = false; });
        };
        rec.start();
        mic.classList.add("cw-rec");
        input.dataset.ph = input.placeholder;
        input.placeholder = mic.dataset.recording;
        stopTimer = setTimeout(function () { if (rec.state === "recording") rec.stop(); }, 120000);
      }).catch(function () { render("system", mic.dataset.error); });
    });
  }

  // на телефоне не разворачиваем чат на весь экран при каждом переходе по сайту
  if (sessionStorage.getItem("cw-open") && !mobile.matches) open();
  else load().then(schedule); // история загружается сразу, чтобы ответ сотрудника подсветил кнопку
})();
