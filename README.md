<div align="center">

# 🎧 botyarazapret 📺

### Zapret (nfqws) для Discord/YouTube на Linux — полностью на Python 🐍

На базе стратегий [Flowseal](https://github.com/Flowseal/zapret-discord-youtube) и [zapret](https://github.com/bol-van/zapret) от bol-van

</div>

> **Что изменилось:** проект полностью переписан с bash на **Python 3 (только стандартная библиотека — ничего доустанавливать не надо)**.
> Интерфейс — цветной **curses**-TUI, проверки доменов — параллельные на **asyncio**, конфиги живут в `~/.config`.
> Старые `./service.sh`, `auto_tune*.sh` и команда `download-deps` удалены — они больше не нужны.

---

## Быстрый старт

```bash
git clone https://github.com/dimasbotyara/botyarazapret.git
cd botyarazapret
python3 zapret.py
```

Всё. При первом запуске программа **сама предложит скачать zapret-latest** (nfqws последней версии + стратегии Flowseal) — никаких отдельных команд для этого нет и не нужно. Дальше откроется curses-меню: выбрать стратегию, запустить, протестировать.

**Требования:** Python ≥ 3.10, nftables **или** iptables, sudo/doas (или root).

---

## Где что лежит

| Что | Путь |
|---|---|
| ⚙️ Конфиг, выбранные сервисы, свои домены, пресеты | `~/.config/botyarazapret/config.json` |
| 📦 Скачанные nfqws и стратегии (`zapret-latest`) | `~/.local/share/botyarazapret/` |
| 🧪 Результаты автоподбора стратегий | `~/.local/share/botyarazapret/results/` |
| 🎯 Кастомные стратегии из репозитория | `./custom-strategies/*.bat` |

Уважаются `XDG_CONFIG_HOME` / `XDG_DATA_HOME`, для тестов есть переопределения `BOTYARAZAPRET_CONFIG_HOME` / `BOTYARAZAPRET_DATA_HOME`. В самом репозитории конфигов больше нет (`conf.env` в прошлом).

## Curses-интерфейс

`python3 zapret.py` без аргументов:

- ▶️ **Запуск/остановка** zapret с выбранной стратегией;
- 🧪 **Автоподбор стратегий** по пресету;
- ⚡ **Быстрая проверка доменов** без запуска стратегии;
- ☑️ **Сервисы чекбоксами** (YouTube, Discord, Telegram, Twitch, GitHub, Instagram — Пробел отметить/снять) и **свои домены** (добавляются в интерфейсе и сохраняются в конфиг);
- 🎛 **Пресеты тестирования**: встроенные «YouTube», «Discord», «YouTube + Discord», «Все сервисы», «Только свои домены» + можно создавать свои из текущего выбора;
- ⚙️ Настройки: стратегия, интерфейс, GameFilter TCP/UDP, бэкенд файрвола (`auto`/`nftables`/`iptables`), число параллельных проверок;
- 🧩 Системный сервис (systemd/OpenRC/runit/s6/dinit), ярлык в меню приложений, работа без пароля (sudoers).

Управление: `↑`/`↓` — навигация, `Пробел` — чекбокс, `Enter` — выбрать, `q`/`Esc` — назад.

## Как устроена быстрая проверка (asyncio)

Раньше `auto_tune.sh` проверял домены через `curl` **по одному**: 10 доменов × 5 секунд таймаута = до 50 секунд на стратегию.

Теперь внутри одной стратегии все домены проверяются **одновременно** (`asyncio.gather` + семафор, по умолчанию 16 параллельных, настраивается):

- время проверки стратегии ≈ время **самого медленного** домена, а не сумма всех;
- TCP/TLS-проверка — чистый stdlib (`asyncio.open_connection`), внешних зависимостей нет;
- QUIC/HTTP3 (для пресета YouTube+Discord) — через `curl --http3`, если он собран с поддержкой HTTP/3, запускается как асинхронный подпроцесс; если нет — помечается как пропущенный и не считается неудачей автоподбора.

Сами стратегии по-прежнему перебираются **последовательно**: две стратегии одновременно включить нельзя, nfqws и правила файрвола конфликтовали бы.

## Как сохранены механизмы `.bat`-стратегий

Парсер (`botyarazapret/strategy.py`) — прямой порт старого `parse_bat_file()`:

1. Из `.bat` берутся `--wf-tcp=` / `--wf-udp=` — порты для файрвола (обязан быть ровно один каждый);
2. Подставляются `%BIN%`, `%LISTS%`, `%GameFilterTCP%`/`%GameFilterUDP%` (вкл → `1024-65535`, выкл → `12`);
3. Каждая секция `--filter-... ... --new` становится аргументами nfqws;
4. Файрвол (`botyarazapret/firewall.py`) ставит те же правила, что и раньше: первые пакеты соединения (`ct original packets 1-6` в nftables / `connbytes 1:6` в iptables) и ответы (`1:3`) — в NFQUEUE № 220, пакеты с fwmark `0x40000000` не трогаются;
5. nfqws запускается с `--daemon --dpi-desync-fwmark=0x40000000 --qnum=220` из каталога со стратегиями.

Имена файлов стратегий при скачивании транслитерируются, как это делал `rename_bat.sh`.

## CLI (для скриптов и сервиса)

TUI — основной интерфейс, но все действия доступны и командами:

```bash
python3 zapret.py run -s general -i eth0 -gt -gu   # запуск, Ctrl+C — стоп
python3 zapret.py kill                              # стоп nfqws + очистить файрвол
python3 zapret.py check youtube.com discord.com     # параллельная проверка доменов
python3 zapret.py test --preset "YouTube + Discord" # автоподбор стратегий по пресету
python3 zapret.py strategy list
python3 zapret.py config show                       # конфиг из ~/.config/botyarazapret/
python3 zapret.py config set general eth0 -gt
python3 zapret.py presets list
python3 zapret.py service install|status|start|stop|restart|remove
python3 zapret.py desktop install
python3 zapret.py setup-permissions                 # sudoers NOPASSWD для nft/nfqws
python3 zapret.py download                          # только перекачать zapret-latest вручную
```

`run` и `daemon` контролируют pidfile `nfqws`: при неожиданном завершении процесса команда завершается с ошибкой, а systemd может перезапустить сервис. Остановка использует pidfile и не ищет посторонние процессы по подстроке в их командной строке.

> Миграция со старой версии: `./service.sh download-deps --default` → просто `python3 zapret.py` (предложит скачать само); `./service.sh …` → `python3 zapret.py …`; `conf.env` в корне → `~/.config/botyarazapret/config.json` (создастся при первом запуске, старые значения перенесите через меню «Настройки»).

## Разработка

```bash
python3 -m unittest discover -s tests -v   # только stdlib, сеть не нужна
```

Структура: `botyarazapret/` — пакет (`tui.py` — curses, `checker.py`/`tester.py` — asyncio, `strategy.py` — парсер .bat, `firewall.py` — nftables/iptables, `downloader.py` — zapret-latest, `services.py` — init-системы/ярлык/sudoers, `config.py`/`paths.py` — XDG-конфиги и пресеты), `zapret.py` — точка входа, `tests/` — тесты парсера, конфига и параллельной проверки.

---

На базе [zapret](https://github.com/bol-van/zapret) (bol-van) и стратегий [Flowseal/zapret-discord-youtube](https://github.com/Flowseal/zapret-discord-youtube). Проверенные версии: nfqws — последний релиз bol-van/zapret (при желании закрепляется в конфиге), стратегии — коммит `ef19845a` Flowseal.

## Аудит переезда с bash (что именно удалено и чем заменено)

Ничего, кроме старого bash-кода и этого README, не удалено: `custom-strategies/*.bat`, `.github/ISSUE_TEMPLATE/*` и история git на месте. Соответствие старого новому:

| Было (bash) | Стало (Python) |
|---|---|
| `service.sh` + `src/cli/*.sh` | `zapret.py` + `botyarazapret/cli.py`, `tui.py` |
| `src/lib/common.sh` (парсер .bat, конфиг, стратегии) | `strategy.py`, `config.py` |
| `src/lib/download.sh` (версии: latest/рекомендованная/вручную/из списка) | `downloader.py` + `zapret.py download [-z/-s/--default/--versions]`, выбор версии — в TUI «Настройки» |
| `src/firewall-backends/*.sh` | `firewall.py` (nftables + iptables) |
| `src/init-backends/*.sh` (systemd/OpenRC/runit/s6/dinit, детект по PID 1, logrotate у OpenRC, finish-файлы runit/s6) | `services.py` |
| `src/lib/permissions.sh` (sudoers `/etc/sudoers.d/botyarazapret` — у нас своё имя файла, легаси `/etc/sudoers.d/zapret` от bash-версии при настройке удаляется, doas.conf, `status`/`remove`, проверка visudo, pidfile + точечное завершение `nfqws`) | `services.py`: `setup_permissions` / `remove_permissions` / `permissions_status`, CLI `setup-permissions [status|remove]` |
| `src/lib/ipswitch.sh`, `src/rename_bat.sh` | `runner.py` (`ipset_mode`/`cycle_ipset_mode`), `strategy.transliterate_filename` |
| `auto_tune.sh` / `auto_tune_youtube.sh` (для YouTube — проверка тела страницы и CDN) | `tester.py` + `checker.py` (та же проверка «youtube» в теле для youtube-доменов) |
| `ci/test_*.sh` (интеграционные тесты стратегий/сервиса на живой системе) | `tests/` на unittest + workflow `.github/workflows/test-strategies.yml` |

Сознательные отличия: ярлык `.desktop` теперь ставится **текущему пользователю** (`~/.local/share/applications`), а не всем в `/usr/share/applications`; интеграционный CI-тест с реальными nftables/systemd заменён юнит-тестами (живой тест сервиса требует root и реальной init-системы — гоняйте вручную: `sudo python3 zapret.py service install`).
