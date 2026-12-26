-- Локальный голос: STT (GigaAM) + TTS (Supertonic) через аудио-мост на своём сервере.
-- Контракт ядра (0.11.x, classic pipeline):
--   transcribe(req): req = { audio_b64, format="wav", rate=16000, model, language } -> { text } | строка
--   speak(req):      req = { text, voice, model, language } -> { audio, audio_b64, rate } (PCM16 mono, rate 16000/24000/48000)
--   voices():        -> список голосов { {id, name, note}, ... }

local M = {}

local DEFAULT_URL = "http://192.168.0.106:8095"
local DEFAULT_VOICE = "F1"

local SUPERTONIC_VOICES = {
  { "F1", "Женский 1" }, { "F2", "Женский 2" }, { "F3", "Женский 3" },
  { "F4", "Женский 4" }, { "F5", "Женский 5" },
  { "M1", "Мужской 1" }, { "M2", "Мужской 2" }, { "M3", "Мужской 3" },
  { "M4", "Мужской 4" }, { "M5", "Мужской 5" },
}

local function cfg()
  local s = jarvis.settings or {}
  local url = s.server_url
  if type(url) ~= "string" or url == "" then url = DEFAULT_URL end
  url = url:gsub("/+$", "")
  local voice = s.voice
  if type(voice) ~= "string" or voice == "" then voice = DEFAULT_VOICE end
  local speed = tonumber(s.speed) or 1.0
  return url, voice, speed
end

local function post_json(url, body, timeout_ms)
  return pcall(jarvis.fetch, url, {
    method = "POST",
    headers = { ["Content-Type"] = "application/json" },
    body = jarvis.json.encode(body),
    timeout_ms = timeout_ms,
  })
end

-- ===== STT =====
function M.transcribe(req)
  if type(req) ~= "table" or type(req.audio_b64) ~= "string" or req.audio_b64 == "" then
    return { text = "" }
  end
  local url = cfg()
  local ok_req, res = post_json(url .. "/stt", { audio_b64 = req.audio_b64 }, 25000)
  if not ok_req then
    jarvis.status("Голос: сервер не отвечает")
    return { text = "" }
  end
  if not res.ok then
    jarvis.status("Голос: сервер кодом " .. tostring(res.status))
    return { text = "" }
  end
  local ok_dec, data = pcall(jarvis.json.decode, res.body)
  if not ok_dec or type(data) ~= "table" then return { text = "" } end
  return { text = tostring(data.text or "") }
end

-- ===== TTS =====
function M.speak(req)
  if type(req) ~= "table" then
    jarvis.log("tts: запрос не таблица: " .. type(req))
    return nil
  end
  local text = req.text
  if type(text) ~= "string" or text:gsub("%s", "") == "" then return nil end
  local url, def_voice, def_speed = cfg()
  local voice = (type(req.voice) == "string" and req.voice ~= "") and req.voice or def_voice
  jarvis.log("tts: синтез " .. tostring(#text) .. " симв., голос " .. tostring(voice))
  local ok_req, res = post_json(url .. "/tts", {
    text = text, voice = voice, speed = def_speed,
  }, 25000)
  if not ok_req then
    jarvis.log("tts: fetch упал: " .. tostring(res))
    return nil
  end
  if type(res) ~= "table" or not res.ok then
    jarvis.log("tts: сервер кодом " .. tostring(res and res.status))
    return nil
  end
  local ok_dec, data = pcall(jarvis.json.decode, res.body)
  if not ok_dec or type(data) ~= "table" then
    jarvis.log("tts: не смог разобрать ответ, " .. tostring(#(res.body or "")) .. " байт")
    return nil
  end
  local audio = data.audio_b64 or data.audio
  if type(audio) ~= "string" or audio == "" then
    jarvis.log("tts: в ответе нет audio: " .. tostring(jarvis.json.encode(data):sub(1, 120)))
    return nil
  end
  local rate = tonumber(data.rate) or 24000
  if rate ~= 16000 and rate ~= 24000 and rate ~= 48000 then rate = 24000 end
  jarvis.log("tts: отдаю " .. tostring(#audio) .. " байт base64, rate " .. rate)
  return { audio = audio, rate = rate }
end

function M.voices()
  local list = {}
  for _, v in ipairs(SUPERTONIC_VOICES) do
    table.insert(list, { id = v[1], name = v[2], note = "локальный Supertonic" })
  end
  return list
end

-- ===== Проверка из панели =====
function M.panel_action(req)
  local action = type(req) == "table" and req.action or nil
  if action ~= "test" then return { message = "Неизвестное действие" } end
  local url, voice = cfg()
  local ok_req, res = pcall(jarvis.fetch, url .. "/health", { timeout_ms = 8000 })
  if not ok_req then
    return { message = "Сервер " .. url .. " не отвечает. Проверьте, что audio-bridge запущен." }
  end
  if not res.ok then
    return { message = "Сервер ответил кодом " .. tostring(res.status) }
  end
  -- Живая проверка TTS: просим синтезировать короткую фразу.
  local ok_t, t = post_json(url .. "/tts", { text = "Проверка связи", voice = voice }, 25000)
  if not ok_t or type(t) ~= "table" or not t.ok then
    return { message = "Сервис доступен, но озвучка не удалась" }
  end
  local ok_d, td = pcall(jarvis.json.decode, t.body)
  if not ok_d or type(td) ~= "table" or type(td.audio_b64) ~= "string" then
    return { message = "Озвучка вернула странный ответ" }
  end
  return { message = "Голосовой сервер работает: озвучка " .. #td.audio_b64 .. " байт base64 готова" }
end

return M