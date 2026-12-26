# jarvis-plugin-local-voice

Голосовой плагин для [YaJarvis](https://docs.neewfpv.com/yajarvis/) (`jarvisd` 0.11.x):
**полностью локальные STT + TTS** через аудио-мост на своём сервере.
Распознавание речи — [GigaAM](https://github.com/salute-developers/GigaAM) (Salute),
озвучка — [Supertonic](https://github.com/SupertonicAudio/Supertonic). Без облаков и API-ключей.

Проверено в связке: Яндекс Станция Лайт (Station Micro) + jarvisd 0.11.6 + сервер Debian
с GigaAM `v3_e2e_rnnt` и Supertonic TTS.

## Архитектура

```
Колонка (jarvisd)                 Сервер в LAN
┌─────────────────┐   HTTP/JSON  ┌──────────────────────────────┐
│ local-voice.lua │ ───────────► │ audio-bridge :8095           │
│  STT: /stt      │              │  ├── GigaAM (CPU)  ← WAV 16k │
│  TTS: /tts      │ ◄─────────── │  └── Supertonic :9150 (docker)│
└─────────────────┘  PCM b64     └──────────────────────────────┘
```

Колонка не может сама гонять нейросети — поэтому плагин — тонкий HTTP-клиент,
а вся «тяжёлая» работа живёт на сервере. Мост (`audio-bridge/`) принимает WAV/текст,
возвращает текст/PCM s16le mono 24 кГц в base64.

## Эндпоинты моста

| Метод | Путь | Тело | Ответ |
|---|---|---|---|
| GET | `/health` | — | `{"ok": true}` |
| POST | `/stt` | `{"audio_b64": "<wav 16k mono>"}` | `{"text": "..."}` |
| POST | `/tts` | `{"text": "...", "voice": "F1", "speed": 1.0}` | `{"audio_b64": "<s16le mono 24000>", "rate": 24000}` |

Голоса Supertonic: `F1`–`F5` (женские), `M1`–`M5` (мужские).

## Установка на сервер

1. Поднимите Supertonic TTS (есть готовые docker-образы, порт 9150):

   ```bash
   docker run -d --name supertonic-tts -p 9150:9150 <образ-supertonic>
   ```

2. Приготовьте образ с Python + gigaam + ffmpeg (в нашем стенде использовался
   `v3rt3p-quasistreaming-gigam:latest`; подойдёт любой Python-образ, где
   `pip install gigaam` и есть `ffmpeg`).

3. Отредактируйте `audio-bridge/docker-compose.yml` под свои пути/имена и запустите:

   ```bash
   docker compose -f audio-bridge/docker-compose.yml up -d
   # лог: docker logs <имя-контейнера> — строки "stt: '<текст>'" и "tts: '<текст>' -> N bytes pcm"
   ```

   Переменные окружения: `GIGAAM_MODEL_NAME=v3_e2e_rnnt`, `TTS_URL=http://<supertonic>:9150`,
   `DEFAULT_VOICE=F1`. Порт — 8095.

⚠️ Если Supertonic и мост в разных docker-сетях — подключите мост к сети Supertonic
(в нашем случае это external-сеть `v3rt3p_default`).

## Установка плагина на колонку

Устанавливаем как обычный плагин, но если у вас есть проблемы с установкой (какие были у меня), то делаем вот так:

~~Загрузку плагинов через браузер **не использовать** (известны инциденты с 0-байтными
файлами → «плагин повреждён»). Только прямое копирование по SSH:~~

```bash
ssh -p 2222 root@<IP-колонки> "mkdir -p /data/opt/jarvisd/plugins/local-voice"
cat main.lua    | ssh -p 2222 root@<IP-колонки> "cat > /data/opt/jarvisd/plugins/local-voice/main.lua"
cat plugin.json | ssh -p 2222 root@<IP-колонки> "cat > /data/opt/jarvisd/plugins/local-voice/plugin.json"

# перезапуск и проверка
ssh -p 2222 root@<IP-колонки> "/etc/init.d/S98jarvisd stop; sleep 1; /etc/init.d/S98jarvisd start"
ssh -p 2222 root@<IP-колонки> "grep -E 'плагины' /tmp/jarvisd/jarvisd.log | tail -4"
```

## Настройка плагина

| Параметр | По умолчанию | Описание |
|---|---|---|
| `server_url` | адрес вашего сервера с мостом, например `http://192.168.1.50:8095` | Базовый URL аудио-моста |
| `voice` | `F1` | Голос озвучки (`F1`–`F5`, `M1`–`M5`) |
| `speed` | `1.0` | Скорость речи (0.5–2.0) |

В профиле колонки выберите «Свой пайплайн (STT → LLM → TTS)»: STT и TTS — этот плагин,
LLM — например [jarvis-plugin-ollama-llm](https://github.com/VidayRU/jarvis-plugin-ollama-llm).

Кнопка проверки в панели плагина (`/health` + короткий живой синтез) — первый инструмент
диагностики: «Сервис доступен, но озвучка не удалась» = мост жив, TTS отваливается.

## Известные ограничения стенда (важно, чтобы не повторяли наши грабли)

1. **Потолок озвучки ≈300 символов.** `jarvis.fetch` в ядре jarvisd ставит лимит
   JSON-ответа **1 МиБ**. PCM 24 кГц mono ≈ 3 КБ/с звука, в base64 ×1.33 — текст длиннее
   ~300–400 символов не пролезает, озвучка молча проваливается. Держите системный промпт
   LLM в духе «отвечай 1–3 предложениями» либо режьте текст в плагине.
2. **Зависание звука колонки (расследовано, не баг плагина).** Если playback-процесс
   `mini1-pcm` (или `aplay`) убивают посреди воспроизведения, ALSA dmix оставляет
   SysV IPC-мусор (shm/sem, ipc_key 1024) — и следующие воспроизведения виснут в
   `poll(/dev/snd/timer, -1)` до ручной очистки (`ipcrm`) или «само-оздоровления» через
   20–30 минут. Плагин здесь ни при чём (он только отдаёт байты), но косвенно повышает
   частоту триггера: длинные/дублирующиеся TTS-ответы чаще приводят к прерываниям плеера.
   Подробности — в README репозитория ядра / в тред-расследовании проекта hackalice.
3. Мост кладёт копию последнего аудио в `/tmp/stt_last.wav` — удобно для отладки
   распознавания; уберите этот блок, если не нужен.

## Совместимость

- jarvisd ≥ 0.11.0, Lua API 1, classic pipeline.
- Лицензия — та же, что у YaJarvis (см. LICENSE репозитория ядра).
