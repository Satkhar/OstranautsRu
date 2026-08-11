# OstranautsRu

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-0.4.1-brightgreen)]()

Перевод Ostranauts на Русский язык

[Количество добавленных строк за день](CHANGELOG_BY_STRINGS.MD)

![Progress](https://img.shields.io/badge/Прогресс-9444%2F22544(41.89%25)-green)

Прогресс учитывает обычные текстовые поля, системные строки,
`conditions_simple`, статьи Ostraka, приложения PDA и игровые подсказки.

## Обновление под новую версию игры

Сначала выполните безопасную проверку без записи файлов:

```shell
python version_upgrade.py --game-dir "ПУТЬ/К/Ostranauts_Data/StreamingAssets/data"
```

В отчёте будут перечислены изменяемые файлы, потерянные идентификаторы,
повторяющиеся ключи и различия токенов или разметки. По умолчанию скрипт
ничего не изменяет.

После проверки можно создать отдельную обновлённую копию:

```shell
python version_upgrade.py --game-dir "ПУТЬ/К/data" --output-dir updated-data
```

Для обновления `src/ostranautsRu/data` на месте используется явный флаг
`--in-place`. Перед этим рабочее дерево Git должно быть чистым.

Скрипт сохраняет русские значения всех полей, включая `strings.json`,
`conditions_simple.json`, статьи Ostraka, названия приложений PDA и
`strBody` подсказок. Каталог `schemas` намеренно не обновляется, а новые файлы
игры не добавляются автоматически. Для перехода на `1.0.0.9` отдельно
учитываются новая схема `tokens/verbs.json`, перенос файла заданий и удалённые
карты станций.

## Отчёт прогресса

```shell
python PercantageTracker.py
```

Команда выводит подробный JSON-отчёт и ничего не записывает. Флаг
`--update-readme` дополнительно обновляет значок прогресса в этом файле.

Данный репозиторий является форком [отсюда](https://steamcommunity.com/sharedfiles/filedetails/?id=3653661769)

## Вклад

Мы приветствуем вклад в проект!

1. Сделайте форк репозитория
2. Создайте новую ветку
3. Закоммитьте изменения
4. Запушьте ветку
5. Откройте PR

## Лицензия
Этот проект распространяется под лицензией GNU GPL v3. Подробности в файле [LICENSE](LICENSE).
Copyright (C) 2026 [SerJo2](https://github.com/SerJo2)
