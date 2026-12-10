# Публикация расширения в Chrome Web Store (unlisted)

Зачем: расширение, установленное из магазина, обновляется на всех компьютерах само. Распакованное — только вручную.

## Что нужно один раз
1. Аккаунт разработчика: https://chrome.google.com/webstore/devconsole — войти Google-аккаунтом офиса, оплатить регистрацию 5 $, подтвердить email.
2. Собрать архив: `python extension-store/build.py` → `extension-store/visumcenter-extension-<версия>.zip` (без localhost).
3. В консоли: **New item** → загрузить ZIP.

## Поля карточки (копировать как есть)

**Store listing**
- Language: Russian (можно добавить German).
- Название берётся из manifest: *Visumcenter Portal Assistant*.
- Summary: Рабочий инструмент сотрудников Visumcenter: вписывает данные дела в форму официального портала.
- Description:
  > Внутренний инструмент для сотрудников Visumcenter Frankfurt. Работает только с личным ключом, который сотрудник создаёт в админке Visumcenter.
  >
  > Сотрудник открывает официальную анкету (визовый портал, электронное разрешение на въезд), выбирает дело клиента и нажимает «Заполнить эту страницу». Расширение вписывает данные из анкеты клиента в поля формы, подсвечивает заполненные поля и показывает панель с остальными данными для ручного копирования. Скан паспорта и фото можно загрузить в поле формы одной кнопкой.
  >
  > Расширение никогда не отправляет формы, не платит и не решает капчу: это делает сотрудник. Каждое открытие дела записывается в журнал.
- Category: Productivity / Workflow & Planning.
- Icon: `store-icon-128.png`. Screenshots (1280×800): `screenshot-1.png`, `screenshot-2.png`.

**Privacy practices**
- Single purpose: Fill official application forms opened by Visumcenter staff with the data of the case the staff member selected.
- Permission justification:
  - `activeTab`: the extension acts only on the tab where the staff member clicks the extension button, to fill that page's form.
  - `scripting`: inject the form-filling script into that tab after the click.
  - `storage`: keep the Visumcenter server address and the staff member's access key locally.
  - Host permission `https://visumcenter.andrii-it.de/*` (and the future visumcenter.de): load the selected case from the Visumcenter server API.
- Remote code: **No**, I am not using remote code.
- Data usage: отметить *Personally identifiable information*, *Authentication information* (ключ). Поставить все три галочки: не продаём, не используем для посторонних целей, не используем для кредитных решений.
- Privacy policy URL: https://visumcenter.andrii-it.de/extension/privacy (после переезда — https://visumcenter.de/extension/privacy).

**Distribution**
- Visibility: **Unlisted** (нет в поиске, ставится по ссылке).
- Regions: все.

Проверка Google обычно занимает от 1 до 3 рабочих дней. После одобрения ссылку на установку вставить в админку (Расширение) вместо ZIP.

## Обновления
Поднять `version` в `extension/manifest.json`, собрать ZIP, в консоли **Package → Upload new package → Submit for review**. После проверки Chrome обновит расширение у всех сотрудников сам.
