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
