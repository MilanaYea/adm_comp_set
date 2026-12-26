# Высокодоступный кластер PostgreSQL

[Отчёт в PDF](Lab-02-PostgreSQL-HA-Report.pdf) · [Протокол SQL](evidence/runs/20261217-164634/transcript.txt) · [Результаты опытов](evidence/runs/20261217-164634/results.csv) · [Снимки экрана](evidence/runs/20261217-164634/screenshots)

Евгений Борисюк и Матвей Муравьев (К3340), Милана Езиева (К3339). В командном репозитории это вторая работа. В методичке задание называется «ЛР 3. HA Postgres Cluster».

Проверили, сможет ли приложение записывать данные после отказа ведущего узла и получит ли вернувшийся узел пропущенные строки автоматически.

## Результаты 17 декабря

| Остановленный узел | Лидер до и после | Выбор нового лидера | Первая успешная запись через HAProxy |
|---|---|---:|---:|
| pg2, штатная остановка | pg2 → pg1 | 2,245 с | 5,838 с |
| pg1, аварийная остановка | pg1 → pg2 | 21,546 с | 23,121 с |
| pg1, остановка реплики | pg2 → pg2 | Не требовался | 2,683 с |

Время отсчитывали от команды остановки. В последнем опыте 2,683 с прошли до контрольного запроса. Простоя такой длительности мы не зафиксировали.

После аварии pg2 принял запись через HAProxy. На pg1 [журнал Patroni](evidence/runs/20261217-164634/abrupt-delta.log) зафиксировал успешное завершение pg_rewind. Прямой запрос к pg1 подтвердил, что узел работает как реплика и уже содержит строку, созданную на pg2 в его отсутствие. Следующая строка также появилась на pg1.

[Запись при отключённом pg1](evidence/runs/20261217-164634/screenshots/09-abrupt-absent.png) · [Маршрутизация HAProxy](evidence/runs/20261217-164634/screenshots/10-abrupt-haproxy-absent.png) · [Проверка после возврата](evidence/runs/20261217-164634/screenshots/11-abrupt-returned.png)

## Ответы на вопросы

**Чем отличаются expose и ports?** Сервисы одной сети Compose обращаются к pg1 по адресу pg1:5432. Для этого публиковать порт на хосте не нужно. Директива expose описывает внутренние порты. Директива ports позволяет подключиться с хоста, в нашем случае по 127.0.0.1:15433.

**Пересоберётся ли образ после restart?** Нет. Dockerfile копирует конфигурации Patroni в образ. После их изменения выполняем docker compose build pg1 и docker compose up -d. Для HAProxy файл конфигурации подключён с хоста, поэтому достаточно проверить его и перезапустить сервис.

## Архитектура и ограничения

```text
psql -> 127.0.0.1:15432 -> HAProxy:5432 -> текущий primary (pg1 ИЛИ pg2)
                               | GET /primary:8008 обоих узлов
                        pg1:5432 <--- WAL ---> pg2:5432
                          Patroni              Patroni
                              \                /
                                ZooKeeper:2181
```

Фактическое направление WAL всегда от primary к replica. Имена узлов не задают роли. Схема для отчёта: `output/architecture.png`.
Два PostgreSQL 15.17 + Patroni 4.1.3, ZooKeeper 3.9.3 (официальный образ), HAProxy 3.0.11.
Базовый и готовые внешние образы закреплены digest в Dockerfile/Compose; Python-зависимости закреплены полностью в `requirements.lock.txt`, исходный выбор - `requirements.txt`.
Debian apt пакеты устанавливаются из репозитория: побайтовая герметичность сборки не заявляется; версии компонентов приведены в evidence/versions.txt. Проверенная платформа Linux x86_64, Docker 29.7.2, Compose 5.5.1.

`synchronous_mode: false` позволяет писать при одном работающем PG. **При аварии возможна потеря последних не дошедших на реплику транзакций (RPO не ноль).** `maximum_lag_on_failover=1MiB` ограничивает выбор кандидата, но не гарантирует жёсткий предел потерь в 1MiB, поскольку позиция лидера в DCS обновляется периодически.
Один ZooKeeper, один HAProxy и один хост - точки отказа. Стенд не является production HA, резервным копированием или PITR. TLS, DCS ACL и аппаратное fencing в эту работу не входят. REST API и stats доступны локально без аутентификации для демонстрации; не публикуйте их наружу.

## Запуск

Начните в корне репозитория. Для запуска нужны Docker Compose и Python 3.

```sh
cd lab2
python3 scripts/init-env.py
docker compose config --quiet
docker compose build pg1
docker compose up -d --wait --wait-timeout 180
python3 scripts/verify.py
```

Скрипт создаёт `.env` с двумя случайными паролями и правами 0600; существующий файл не заменяет. `.env.example` показывает имена переменных. Реальный `.env` исключён из Git и Docker build context. Не выводите `docker compose config` без `--quiet`: развёрнутый конфиг содержит пароли. Не меняйте пароль только в `.env` у существующей базы: SQL-роли нужно менять согласованно.
Для запуска необходим доступ к Docker. Проверьте его командой `docker info`.
Только `pg1` содержит секцию build; один собранный образ используется обеими БД. Compose project: `admcompnet-pgha-465265`, фиксированных `container_name` нет. Четыре именованных volume: `pg1-data`, `pg2-data`, `zoo-data`, `zoo-log`. Они имеют префикс проекта и не связаны с другими работами.
Healthchecks проверяют PostgreSQL через Patroni `/health`, ZooKeeper через `zkServer.sh status`, HAProxy через `/health` HTTP frontend. Это готовность процессов; функциональные доказательства даёт скрипт SQL-проверок.

| Назначение | На хосте | В Docker-сети |
|---|---|---|
| SQL текущего primary через HAProxy | 127.0.0.1:15432 | haproxy:5432 |
| Прямое SQL pg1 | 127.0.0.1:15433 | pg1:5432 |
| Прямое SQL pg2 | 127.0.0.1:15434 | pg2:5432 |
| Patroni pg1 / pg2 | 127.0.0.1:18008 / 18009 | pg1:8008 / pg2:8008 |
| HAProxy stats | http://127.0.0.1:17000/ | haproxy:7000 |
| ZooKeeper | не опубликован | zoo:2181 |

Порт 5432 хоста занят другой БД, поэтому выбран 15432. `expose` не публикует порт; `ports` публикует. Сервисы одной Compose-сети обращаются по имени сервиса и **внутреннему** порту.

## Подключение без установки psql на хост

```sh
sh scripts/psql.sh pg1 haproxy    # клиент внутри pg1, сервер через HAProxy
sh scripts/psql.sh pg1 pg1        # прямой доступ к pg1
sh scripts/psql.sh pg2 pg2        # прямой доступ к pg2
```

В psql:

```sql
SELECT pg_is_in_recovery(), inet_server_addr(), inet_server_port();
SELECT * FROM public.ha_lab ORDER BY created_at;
-- На primary:
SELECT application_name, state, sync_state, replay_lsn FROM pg_stat_replication;
```

`false` - primary, `true` - replica. Для клиента через хост: host=127.0.0.1, port=15432, db/user=postgres, пароль из локального `.env` (вводите через prompt, не помещайте в историю команд).

```sh
docker compose exec pg1 patronictl -c /etc/patroni/postgres1.yml list
curl -s http://127.0.0.1:18008/patroni
curl -s http://127.0.0.1:18009/patroni
curl -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18008/primary
```

Для replica `/primary` возвращает 503. В HAProxy этот узел отмечается DOWN для writable backend - это ожидаемо, хотя сама реплика исправна.

## Полная демонстрация отказа и возврата

```sh
python3 scripts/verify.py --scenario
```

Это **активная** проверка: создаёт только `public.ha_lab` со своими уникальными маркерами, принудительно останавливает обнаруженный лидер именно данного проекта (`docker compose stop -t 0`), возвращает его и пересоздаёт контейнеры этого проекта с сохранением volumes. Чужие контейнеры не затрагивает. Без `--scenario` выполняет только проверку ролей/маршрута и сохраняет состояние.

Последовательность:

1. SQL и `/primary` подтверждают ровно один primary и одну replica.
2. Создание таблицы и запись непосредственно на primary; ожидание строки на replica.
3. Прямая запись на replica должна завершиться `cannot execute INSERT in a read-only transaction`.
4. Чтение через HAProxy; аварийная остановка фактического лидера.
5. Ожидание promotion второго узла; новая запись через новое соединение к HAProxy, пока старый узел остановлен. Измеряется время от stop до успешной записи с разрешением опроса 1с и накладными расходами Docker.
6. `docker compose start` старого primary. **Без ручного rewind, reinit или удаления volume.** Ожидание его роли replica и прямое чтение пропущенной строки.
7. Следующая запись через proxy и ожидание репликации на вернувшийся узел. Проверка отсутствия двух writable primary в выборках SQL.
8. `docker compose down` **без `-v`**, затем `up -d --wait`; проверка прежнего system identifier и всех трёх маркеров на обоих узлах.

Текущие соединения при отказе могут разрываться. HAProxy направляет новые соединения; клиент должен reconnect/retry и учитывать неоднозначный исход прерванного COMMIT. Время одного опыта не является SLA. Скрипт имеет ограниченные ожидания 120/180с и завершится ошибкой, если условия не выполнены. При сбое смотреть последний `evidence/runs/*/transcript.txt` и логи; он не подменяет ошибку успехом и не удаляет данные.

## Автоматическое восстановление

`use_pg_rewind=true`; initdb включает checksums, также включены `wal_log_hints` и `full_page_writes`. При смене timeline Patroni может выполнить pg_rewind, затем запустить бывший primary в recovery от нового лидера. WAL удерживается replication slots и `wal_keep_size=256MB`; `max_slot_wal_keep_size=1GB` ограничивает рост. Длительное отсутствие может превысить удержание WAL; непрерывного архива здесь нет.

`remove_data_directory_on_rewind_failure` и `remove_data_directory_on_diverged_timelines` разрешают Patroni автоматически пересоздать **локальную реплику** из нового primary, если необходимо. Это осознанно допустимо для двух отдельных учебных volumes: новый primary при этом не удаляется. Старые изменения на расходящейся ветке не сливаются с новой историей. Реально использованный путь подтверждается логами, а не наличием настройки. Не переносите эти опции на пользовательские БД без политики восстановления.

## Изменение конфигурации и остановка

Конфиги PG копируются в образ. После их изменения:

```sh
docker compose build pg1
docker compose up -d --wait --wait-timeout 180
```

`docker compose restart` образ не пересобирает. `bootstrap.dcs` применяется только при первичной инициализации; рабочую динамическую настройку меняют через `patronictl edit-config`, а не удалением БД. После редактирования bind-mounted HAProxy cfg:

```sh
docker compose exec haproxy haproxy -c -f /usr/local/etc/haproxy/haproxy.cfg
docker compose restart haproxy
```

Без удаления данных:

```sh
docker compose stop             # оставляет контейнеры и volumes
docker compose up -d --wait --wait-timeout 180
# Или: docker compose down      # удаляет контейнеры/сеть, volumes сохраняет
```

## Диагностика

| Симптом | Проверка и действие |
|---|---|
| permission denied Docker socket | Проверить `docker info` в разрешённой сессии; не делать chmod 666 и не запускать daemon наугад. |
| bind: address already in use | Проверить занятые порты; изменить только host-часть ports в этом Compose, не останавливать чужой сервис. |
| Узлы Up, но SQL не работает | `docker compose ps`, `docker compose logs --tail 100 pg1 pg2 zoo`; затем verify.py. |
| HAProxy видит replica DOWN | Для writable backend это правильно; primary должен быть UP. Проверить `/primary`, не `/health`. |
| Старый узел не вернулся | Смотреть rewind/WAL/basebackup в его логе и leader через patronictl. Не стартовать postmaster вручную. |
| После правки YAML настройки прежние | Различать COPY/build и bootstrap.dcs/DCS; см. выше. |
| После восстановления сети backend не найден | В HAProxy настроен Docker DNS resolver 127.0.0.11. Проверить API и SQL непосредственно на каждом узле. |

## Повторение трёх опытов

Понадобятся Node.js и Chromium. Скрипт по очереди останавливает и возвращает узлы учебного кластера.

```sh
npm install
npx playwright install chromium
python3 scripts/experiments.py
```

Сценарий открывает временную страницу только на 127.0.0.1:18765 и закрывает её после проверки. Он не выводит пароли. При уже установленном совместимом браузере можно задать CHROMIUM_PATH; при нестандартном размещении модуля — PLAYWRIGHT_MODULE. Обычная проверка `python3 scripts/verify.py` не требует Node.js и браузера.

Все Python/shell-скрипты определяют корень относительно своего файла. После распаковки комплекта перейдите в его корень и выполните команды запуска выше. Проверяйте, что на машине нет другого экземпляра этого же проекта: фиксированное Compose project name обеспечивает привязку к учебным volumes. Распакованный комплект не следует параллельно поднимать поверх работающего стенда.

## Проверка доступности 26.12.2026

Оба узла отвечали на прямые SQL-запросы, но Patroni возвращал 503 на обоих адресах /primary. HAProxy исключил оба узла из маршрутизации. Для восстановления локального стенда с сохранением томов выполнили следующие команды. Во время перезапуска подключения прерываются.

```sh
docker compose stop haproxy pg2 pg1
docker compose restart zoo
docker compose up -d --wait --wait-timeout 120
python3 scripts/verify.py
```

[Результат проверки](evidence/runs/20261226-172915/transcript.txt) — pg2 принимает подключения через HAProxy, pg1 получает WAL без отставания. Время переключения в таблице измерено отдельно 17 декабря.
