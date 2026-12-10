// Заполнение формы портала данными дела. Работает в открытой вкладке сотрудника.
// Ничего не отправляет: не нажимает «Далее», «Оплатить», «Отправить» и не трогает капчу.
// Поле распознаётся по подписи (label, aria-label, placeholder, текст рядом) и разделу страницы.
(function () {
  "use strict";
  if (window.__vcFill) return;

  // ---------- значения дела, приведённые к виду порталов ----------
  const COUNTRIES = {
    GERMANY: ["germany", "deutschland", "германия", "deu", "de", "german", "deutsch", "deutsche", "немецкое", "германии"],
    AUSTRIA: ["austria", "österreich", "австрия", "aut", "at"],
    SWITZERLAND: ["switzerland", "schweiz", "швейцария", "che", "ch"],
    RUSSIA: ["russia", "russian federation", "russland", "россия", "рф", "rus", "ru", "российское"],
    UKRAINE: ["ukraine", "украина", "ukr", "ua"],
    BELARUS: ["belarus", "weißrussland", "беларусь", "blr", "by"],
    KAZAKHSTAN: ["kazakhstan", "kasachstan", "казахстан", "kaz", "kz"],
    POLAND: ["poland", "polen", "польша", "pol", "pl"],
    NETHERLANDS: ["netherlands", "niederlande", "нидерланды", "nld", "nl"],
    FRANCE: ["france", "frankreich", "франция", "fra", "fr"],
    ITALY: ["italy", "italien", "италия", "ita", "it"],
    SPAIN: ["spain", "spanien", "испания", "esp", "es"],
    "UNITED KINGDOM": ["united kingdom", "uk", "großbritannien", "великобритания", "gbr", "gb"],
    "UNITED STATES": ["united states", "usa", "сша", "usa", "us"],
    ISRAEL: ["israel", "израиль", "isr", "il"],
    TURKEY: ["turkey", "türkei", "турция", "tur", "tr", "turkiye"],
    LATVIA: ["latvia", "lettland", "латвия", "lva", "lv"],
    LITHUANIA: ["lithuania", "litauen", "литва", "ltu", "lt"],
    ESTONIA: ["estonia", "estland", "эстония", "est", "ee"],
    MOLDOVA: ["moldova", "moldau", "молдова", "mda", "md"],
    GEORGIA: ["georgia", "georgien", "грузия", "geo"],
    ARMENIA: ["armenia", "armenien", "армения", "arm", "am"],
    AZERBAIJAN: ["azerbaijan", "aserbaidschan", "азербайджан", "aze", "az"],
    UZBEKISTAN: ["uzbekistan", "usbekistan", "узбекистан", "uzb", "uz"],
    INDIA: ["india", "indien", "индия", "ind", "in"],
    CHINA: ["china", "китай", "chn", "cn"],
    VIETNAM: ["vietnam", "viet nam", "вьетнам", "vnm", "vn"],
    THAILAND: ["thailand", "таиланд", "tha", "th"],
  };
  const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];

  function norm(s) { return String(s || "").toLowerCase().replace(/[\s ]+/g, " ").replace(/[*:()]/g, "").trim(); }
  function countryKey(v) {
    const n = norm(v).replace(/\./g, "");
    for (const [en, list] of Object.entries(COUNTRIES)) if (n === en.toLowerCase() || list.includes(n)) return en;
    return "";
  }
  function splitName(full) {
    const parts = String(full || "").trim().split(/\s+/);
    if (parts.length < 2) return { first: parts[0] || "", last: parts[0] || "" };
    return { first: parts.slice(0, -1).join(" "), last: parts[parts.length - 1] };
  }
  function splitPhone(p) {
    const s = String(p || "").trim();
    const m = s.match(/^(?:\+|00)(\d{1,3})[\s\-/()]*(.*)$/);
    if (m) return { cc: m[1], num: m[2].replace(/\D/g, "") };
    return { cc: "49", num: s.replace(/\D/g, "").replace(/^0/, "") };
  }

  function derive(values) {
    const v = Object.assign({}, values);
    const f = splitName(v.father_name), m = splitName(v.mother_name), e = splitName(v.emergency_name), s = splitName(v.spouse_name);
    Object.assign(v, { father_first: f.first, father_last: f.last, mother_first: m.first, mother_last: m.last,
      emergency_first: e.first, emergency_last: e.last, spouse_first: s.first, spouse_last: s.last });
    const ph = splitPhone(v.phone), eph = splitPhone(v.emergency_phone), wph = splitPhone(v.employer_phone);
    Object.assign(v, { phone_cc: ph.cc, phone_num: ph.num, emergency_phone_cc: eph.cc, emergency_phone_num: eph.num,
      employer_phone_cc: wph.cc, employer_phone_num: wph.num });
    v.has_employer = ["employed", "self_employed", "student"].includes(v.occupation) ? "yes" : (v.occupation ? "no" : "");
    v.sex_word = v.sex === "m" ? "male" : v.sex === "f" ? "female" : "";
    v.passport_country = v.citizenship;
    v.home_line1 = String(v.home_address || "").split(/\n|,/)[0].trim();
    v.never = "no";
    v.phone_type = "mobile";
    return v;
  }

  // ---------- правила: подпись поля → ключ значения ----------
  // ctx — раздел страницы (заголовок над полем); seq — если подписи повторяются (родители: сначала отец, потом мать)
  const R = (key, re, extra) => Object.assign({ key, re }, extra || {});
  const RULES = [
    R("emergency_first", /emergency.*(first|given)|notfall.*vorname/),
    R("emergency_last", /emergency.*(family|last|surname)|notfall.*nachname/),
    R("emergency_phone_cc", /emergency.*country code/),
    R("emergency_phone_num", /emergency.*(phone|telephone)/),
    R("emergency_email", /emergency.*e-?mail/),
    R("emergency_name", /emergency.*name|contact.*emergency/),
    R("us_contact", /point of contact|u\.?s\.? contact/),
    R("employer_name", /employer name|name of (the )?employer|company name|organi[sz]ation name|employer\/business/),
    R("employer_address", /employer address|address of (the )?employer|company address|office address/),
    R("employer_phone_num", /employer (tele)?phone|office phone/),
    R("job_title", /job title|designation|position|occupation details|profession$/),
    R("father_last", /family name|surname|last name/, { ctx: /parent|father/, seq: ["father_last", "mother_last"] }),
    R("father_first", /first|given/, { ctx: /parent|father/, seq: ["father_first", "mother_first"] }),
    R("father_name", /father'?s? (full )?name|name of father|father name/),
    R("mother_name", /mother'?s? (full )?name|name of mother|mother name/),
    R("father_nationality", /father'?s? nationality/),
    R("mother_nationality", /mother'?s? nationality/),
    R("father_birth_place", /father'?s? place of birth/),
    R("mother_birth_place", /mother'?s? place of birth/),
    R("spouse_name", /spouse'?s? (full )?name|name of spouse/),
    R("spouse_nationality", /spouse'?s? nationality/),
    R("spouse_birth_place", /spouse'?s? place of birth/),
    R("last_name_latin", /^(family name|surname|last name|nachname)\b|^surname|applicant.*(family|surname)/),
    R("first_name_latin", /^(first \(?given\)? name|given name|first name|vorname)|given name/),
    R("birth_date", /date of birth|birth ?date|dob\b|geburtsdatum/),
    R("birth_place", /(city|town|place) of birth|birth (city|place)|geburtsort/),
    R("birth_country", /country of birth|birth country|geburtsland/),
    R("passport_country", /issuing country|country of issue|issuing state/),
    R("citizenship", /citizenship|nationality|staatsangeh/),
    R("passport_number", /passport (no|number)|document number|reisepassnummer|passnummer/),
    R("passport_issue_date", /(date of )?issu(e|ance)( date)?|ausstellungsdatum/),
    R("passport_expiry_date", /expir|valid until|date of expiry|gültig bis/),
    R("passport_authority", /issuing authority|place of issue|ausstellende/),
    R("national_id", /national id|personal id|identification number|identity card number/),
    R("email", /e-?mail/),
    R("phone_type", /telephone type|phone type/),
    R("phone_cc", /country code/),
    R("phone_num", /(tele)?phone|mobile|handy/),
    R("home_line1", /address line 1|street/),
    R("home_address", /^(home |residential |permanent |present )?address/),
    R("sex_word", /^sex$|gender|geschlecht/),
    R("religion", /religion/),
    R("visible_marks", /visible (identification )?mark|identification mark/),
    R("places_to_visit", /places? (likely )?to (be )?visit/),
    R("port_arrival", /port of arrival|arrival (port|airport)/),
    R("port_exit", /port of exit|exit (port|airport)/),
    R("entry_checkpoint", /entry (through )?(checkpoint|port|gate)|port of entry/),
    R("exit_checkpoint", /exit (through )?(checkpoint|port|gate)/),
    R("arrival_date", /(expected |intended )?(date of )?(arrival|entry)( date)?/),
    R("departure_date", /(date of )?(departure|exit)( date)?/),
    R("accommodation", /hotel|accommodation|address (in|while in)|stay address/),
    R("flight_number", /flight (no|number)/),
    R("ref_india", /reference.*india/),
    R("ref_home", /reference.*(home|country of residence)/),
    R("countries_visited", /countries visited/),
  ];
  // вопросы «Да/Нет» (радио или выпадающий список): текст вопроса → ключ ответа
  const QUESTIONS = [
    [/other names|aliases/, "other_names"],
    [/citizen or national of any other country|other citizenship|other nationalit/, "other_citizenship"],
    [/passport or national identity card for travel by any other country|other (valid )?passport/, "other_passports"],
    [/global entry|nexus|sentri/, "never"],
    [/current or previous employer/, "has_employer"],
    [/in transit/, "transit"],
    [/physical or mental disorder/, "q_health"],
    [/arrested or convicted for a crime|serious damage to property/, "q_crime"],
    [/illegal drugs/, "q_drugs"],
    [/terrorist activities|espionage|sabotage|genocide/, "q_terror"],
    [/fraud or misrepresented/, "q_fraud"],
    [/seeking employment|employed in the united states/, "q_work"],
    [/denied a u\.?s\.? visa|refused admission/, "q_refused"],
    [/longer than the admission period/, "q_overstay"],
    [/(cuba, )?iran, iraq, libya|north korea, somalia/, "q_countries"],
    [/visited india before/, "visited_before"],
    [/refused|denied/, "refused_before"],
    [/saarc/, "saarc_visited"],
    [/arrested|prosecuted|convicted/, "q_arrested"],
    [/deported|refused entry/, "q_deported"],
    [/asylum/, "q_asylum"],
  ];

  // ---------- чтение страницы ----------
  function ownText(node) {
    let out = "";
    node.childNodes.forEach((n) => {
      if (n.nodeType === 3) out += n.nodeValue + " ";
      else if (n.nodeType === 1 && !/^(SELECT|OPTION|SCRIPT|STYLE|INPUT|TEXTAREA|BUTTON)$/.test(n.tagName)) out += ownText(n) + " ";
    });
    return out;
  }
  function labelOf(el) {
    const parts = [];
    if (el.getAttribute("aria-label")) parts.push(el.getAttribute("aria-label"));
    const lb = el.getAttribute("aria-labelledby");
    if (lb) lb.split(/\s+/).forEach((id) => { const x = document.getElementById(id); if (x) parts.push(x.textContent); });
    if (el.id) document.querySelectorAll('label[for="' + CSS.escape(el.id) + '"]').forEach((l) => parts.push(ownText(l)));
    const wrap = el.closest("label"); if (wrap) parts.push(ownText(wrap));
    if (el.placeholder) parts.push(el.placeholder);
    return norm(parts.join(" "));
  }
  function groupText(el) {
    let p = el.parentElement;
    for (let i = 0; i < 4 && p; i++, p = p.parentElement) {
      const t = norm(ownText(p));
      if (t.length > 2 && t.length < 260) return t;
    }
    return "";
  }
  function sectionOf(el) {
    // ближайший заголовок/legend выше поля
    const fs = el.closest("fieldset"); if (fs && fs.querySelector("legend")) return norm(fs.querySelector("legend").textContent);
    const all = Array.from(document.querySelectorAll("h1,h2,h3,h4,h5,legend,.section-title,.panel-title,.card-header"));
    let best = "";
    for (const h of all) if (h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) best = h.textContent; else break;
    return norm(best);
  }
  function visible(el) { return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length) && !el.disabled && !el.readOnly; }

  // ---------- запись значения так, чтобы увидели Angular/React ----------
  function setNative(el, value) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
    el.focus(); setter.call(el, value);
    ["input", "change", "blur"].forEach((t) => el.dispatchEvent(new Event(t, { bubbles: true })));
  }
  function mark(el, ok) { el.style.outline = ok ? "2px solid #22a06b" : "2px solid #f5b300"; el.style.outlineOffset = "1px"; el.dataset.vcFilled = ok ? "1" : "0"; }

  function fmtDate(iso, el) {
    const m = String(iso).match(/^(\d{4})-(\d{2})-(\d{2})$/); if (!m) return iso;
    const ph = norm(el.placeholder || el.getAttribute("data-format") || "");
    if (el.type === "date") return iso;
    if (/mm\/dd/.test(ph)) return m[2] + "/" + m[3] + "/" + m[1];
    if (/dd\.mm/.test(ph)) return m[3] + "." + m[2] + "." + m[1];
    if (/yyyy-mm/.test(ph)) return iso;
    if (/mon|mmm/.test(ph)) return m[3] + "-" + MONTHS[+m[2] - 1].toUpperCase() + "-" + m[1];
    return m[3] + "/" + m[2] + "/" + m[1];
  }
  function selectKind(sel) {
    const opts = Array.from(sel.options).map((o) => norm(o.text)).filter(Boolean);
    if (opts.filter((t) => /^(19|20)\d\d$/.test(t)).length > 10) return "year";
    if (opts.filter((t) => MONTHS.some((m) => t.startsWith(m))).length >= 12) return "month";
    const nums = opts.filter((t) => /^\d{1,2}$/.test(t)).map(Number);
    if (nums.length >= 28 && Math.max(...nums) >= 28) return "day";
    if (nums.length >= 12 && Math.max(...nums) === 12) return "month";
    return "";
  }
  function pickOption(sel, wanted) {
    const w = norm(wanted); if (!w) return false;
    const opts = Array.from(sel.options).filter((o) => o.value !== "" && !o.disabled);
    const cands = [w];
    const ck = countryKey(wanted); if (ck) cands.unshift(ck.toLowerCase(), ...COUNTRIES[ck]);
    for (const c of cands) {
      const o = opts.find((o) => norm(o.text) === c || norm(o.value) === c);
      if (o) { setNative(sel, o.value); return true; }
    }
    const o = opts.find((o) => norm(o.text).startsWith(cands[0]) || (cands[0].length > 3 && norm(o.text).includes(cands[0])));
    if (o) { setNative(sel, o.value); return true; }
    return false;
  }
  function yesNo(v) { return v === "yes" ? /^(yes|ja|да|y|true)$/ : v === "no" ? /^(no|nein|нет|n|false)$/ : null; }

  // ---------- заполнение ----------
  window.__vcFill = function (payload) {
    const v = derive(payload.values || {});
    const over = !!payload.overwrite;
    const seqUsed = {};
    let filled = 0, unknown = 0;
    const usedKeys = new Set();

    // 1) вопросы Да/Нет на радио-кнопках
    const groups = {};
    document.querySelectorAll('input[type=radio]').forEach((r) => { if (r.name && visible(r)) (groups[r.name] = groups[r.name] || []).push(r); });
    Object.values(groups).forEach((radios) => {
      const box = radios[0].closest("fieldset") || radios[0].parentElement.parentElement.parentElement;
      const q = norm(ownText(box) + " " + (box.querySelector("legend") ? box.querySelector("legend").textContent : ""));
      const hit = QUESTIONS.find(([re]) => re.test(q));
      const sexGroup = /sex|gender/.test(q);
      const key = hit ? hit[1] : sexGroup ? "sex_word" : null;
      if (!key || v[key] === undefined || v[key] === "") return;
      if (!over && radios.some((r) => r.checked)) return;
      const re = key === "sex_word" ? new RegExp("^" + v.sex_word) : yesNo(v[key]);
      const target = re && radios.find((r) => re.test(norm(labelOf(r) || r.value)));
      if (target) { target.click(); mark(target, true); filled++; usedKeys.add(key); }
    });

    // 2) поля ввода и списки
    const controls = Array.from(document.querySelectorAll("input, select, textarea")).filter((el) =>
      visible(el) && !/^(hidden|submit|button|reset|image|file|radio|checkbox|password)$/.test(el.type) && !el.dataset.vcSkip);
    for (const el of controls) {
      if (!over && el.value && el.tagName !== "SELECT") continue;
      if (!over && el.tagName === "SELECT" && el.selectedIndex > 0) continue;
      if (/captcha/i.test((el.name || "") + (el.id || ""))) continue;
      const own = labelOf(el), grp = groupText(el), ctx = sectionOf(el);
      let rule = null;
      for (const text of [own, grp]) {
        if (!text) continue;
        rule = RULES.find((r) => r.re.test(text) && (!r.ctx || r.ctx.test(ctx) || r.ctx.test(text)));
        if (rule) break;
      }
      // вопрос Да/Нет в выпадающем списке
      if (!rule && el.tagName === "SELECT") {
        const q = QUESTIONS.find(([re]) => re.test(own + " " + grp));
        if (q && v[q[1]]) { const ok = pickOption(el, v[q[1]] === "yes" ? "yes" : "no"); mark(el, ok); ok ? filled++ : unknown++; continue; }
      }
      if (!rule) { if (el.required || el.getAttribute("aria-required") === "true") { mark(el, false); unknown++; } continue; }
      let key = rule.key;
      if (rule.seq) { const n = seqUsed[rule.re] || 0; key = rule.seq[Math.min(n, rule.seq.length - 1)]; seqUsed[rule.re] = n + 1; }
      const value = v[key];
      if (value === undefined || value === "") continue;
      let ok = false;
      if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
        if (el.tagName === "SELECT") {
          const kind = selectKind(el), [y, m, d] = value.split("-");
          const want = kind === "year" ? y : kind === "month" ? null : kind === "day" ? String(+d) : value;
          if (kind === "month") {
            const o = Array.from(el.options).find((o) => norm(o.text).startsWith(MONTHS[+m - 1]) || +o.value === +m || norm(o.text) === String(+m) || norm(o.text) === m);
            if (o) { setNative(el, o.value); ok = true; }
          } else ok = pickOption(el, want) || pickOption(el, d);
        } else { setNative(el, fmtDate(value, el)); ok = true; }
      } else if (el.tagName === "SELECT") {
        ok = pickOption(el, value) || pickOption(el, (payload.fields || []).find((f) => f.key === key)?.display || "");
      } else {
        const max = el.maxLength > 0 ? el.maxLength : 10000;
        setNative(el, String(value).replace(/\s*\n\s*/g, el.tagName === "TEXTAREA" ? "\n" : ", ").slice(0, max)); ok = true;
      }
      mark(el, ok); if (ok) { filled++; usedKeys.add(key); } else unknown++;
    }
    panel(payload, v, filled, unknown);
    return { filled, unknown };
  };

  // ---------- файлы: фото и скан в поле загрузки ----------
  window.__vcAttach = function (p) {
    const inputs = Array.from(document.querySelectorAll("input[type=file]"));
    if (!inputs.length) return { ok: false };
    const want = p.kind === "photo" ? /photo|picture|image|selfie|face|foto/ : /passport|bio|document|scan|pass/;
    const target = inputs.find((i) => want.test(norm(labelOf(i) + " " + groupText(i) + " " + (i.name || "") + " " + (i.id || ""))) && !i.files.length)
      || inputs.find((i) => !i.files.length) || inputs[0];
    const bin = atob(p.b64), arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    const dt = new DataTransfer(); dt.items.add(new File([arr], p.name, { type: p.type || "application/octet-stream" }));
    target.files = dt.files;
    ["input", "change"].forEach((t) => target.dispatchEvent(new Event(t, { bubbles: true })));
    return { ok: true };
  };

  // ---------- панель с данными дела (для ручного копирования того, что не распознано) ----------
  function panel(payload, v, filled, unknown) {
    let box = document.getElementById("vc-panel");
    if (box) box.remove();
    box = document.createElement("div"); box.id = "vc-panel";
    box.style.cssText = "position:fixed;right:12px;bottom:12px;z-index:2147483647;width:330px;max-height:60vh;overflow:auto;background:#fff;" +
      "border:1px solid #c8d0dc;border-radius:10px;box-shadow:0 8px 28px rgba(0,0,0,.18);font:12px/1.35 system-ui,sans-serif;color:#1b2433";
    const head = document.createElement("div");
    head.style.cssText = "position:sticky;top:0;background:#0b3d91;color:#fff;padding:8px 10px;display:flex;justify-content:space-between;align-items:center";
    head.textContent = "Visumcenter · дело " + (payload.caseShort || "") + " · заполнено " + filled + (unknown ? ", проверить " + unknown : "");
    const x = document.createElement("button"); x.textContent = "×"; x.style.cssText = "background:none;border:0;color:#fff;font-size:16px;cursor:pointer";
    x.onclick = () => box.remove(); head.appendChild(x); box.appendChild(head);
    const note = document.createElement("div"); note.style.cssText = "padding:6px 10px;color:#6b7686";
    note.textContent = "Зелёные поля заполнены, жёлтые проверьте. Нажмите на значение, чтобы скопировать. Капчу, оплату и отправку делаете вы.";
    box.appendChild(note);
    (payload.fields || []).forEach((f) => {
      if (!f.value) return;
      const row = document.createElement("div"); row.style.cssText = "padding:4px 10px;border-top:1px solid #eef1f5;cursor:pointer";
      const l = document.createElement("div"); l.style.color = "#6b7686"; l.textContent = f.label;
      const val = document.createElement("div"); val.style.fontWeight = "600"; val.textContent = f.type === "select" ? f.display : f.value;
      row.append(l, val);
      row.onclick = () => { navigator.clipboard.writeText(val.textContent); val.style.color = "#22a06b"; };
      box.appendChild(row);
    });
    document.body.appendChild(box);
  }
})();
