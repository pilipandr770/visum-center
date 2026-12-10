// Меню на телефоне: кнопка-«бургер» раскрывает навигацию, язык и вход.
(function () {
  "use strict";
  var btn = document.querySelector(".burger");
  var header = document.querySelector(".site-header");
  if (!btn || !header) return;
  function set(open) {
    header.classList.toggle("menu-open", open);
    btn.setAttribute("aria-expanded", open ? "true" : "false");
  }
  btn.addEventListener("click", function () { set(!header.classList.contains("menu-open")); });
  header.querySelectorAll(".nav a").forEach(function (a) { a.addEventListener("click", function () { set(false); }); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") set(false); });
  window.matchMedia("(min-width: 901px)").addEventListener("change", function (m) { if (m.matches) set(false); });
})();

// Анкета: условные поля (data-show-field / data-show-in) видны, только если выбран нужный ответ
(function () {
  "use strict";
  var deps = document.querySelectorAll("[data-show-field]");
  if (!deps.length) return;
  function update() {
    deps.forEach(function (el) {
      var form = el.closest("form");
      var ctl = form && form.querySelector("[name='" + el.dataset.showField + "']");
      var visible = !!ctl && !ctl.closest("label[hidden]") && el.dataset.showIn.split("|").indexOf(ctl.value) >= 0;
      el.hidden = !visible;
    });
  }
  document.addEventListener("change", update);
  update();
  update(); // второй проход — для цепочек условий
})();
