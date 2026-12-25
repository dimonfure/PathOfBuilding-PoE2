-- Path of Building
--
-- Module: GuideSync
-- Local guide catalogue, translator config and background CLI runner for tools/guide_sync.
--
local dkjson = require "dkjson"

local GuideSync = { }

local SITES = {
	{ id = "maxroll", label = "Maxroll" },
	{ id = "mobalytics", label = "Mobalytics" },
	{ id = "icy-veins", label = "Icy Veins" },
	{ id = "poe-vault", label = "PoE Vault" },
	{ id = "poe-forum", label = "PoE Forum" },
	{ id = "other", label = "Другой" },
}

GuideSync.sites = SITES

local function slash(path)
	return (path or ""):gsub("\\", "/")
end

local function fileExists(path)
	local f = io.open(path, "rb")
	if f then
		f:close()
		return true
	end
	return false
end

function GuideSync.ReadFile(path)
	local f = io.open(path, "rb")
	if not f then
		return nil
	end
	local data = f:read("*a")
	f:close()
	return data
end

function GuideSync.WriteFile(path, data)
	local f = io.open(path, "wb")
	if not f then
		return false
	end
	f:write(data)
	f:close()
	return true
end

function GuideSync.RepoRoot()
	local script = slash(GetScriptPath and GetScriptPath() or ".")
	local candidates = {
		script,
		script .. "/..",
		slash(GetWorkDir and GetWorkDir() or "."),
		slash(GetRuntimePath and GetRuntimePath() or "."),
	}
	for _, root in ipairs(candidates) do
		if fileExists(root .. "/src/L10n/ru_exact.tsv") or fileExists(root .. "/L10n/ru_exact.tsv") then
			if fileExists(root .. "/src/L10n/ru_exact.tsv") then
				return root
			end
			return slash(root .. "/..")
		end
	end
	return script:match("^(.*)/[^/]+$") or script
end

function GuideSync.UserDataDir()
	local user = main and main.userPath
	if not user or user == "" then
		user = slash((GetScriptPath and GetScriptPath()) or ".") .. "/"
	else
		user = slash(user)
	end
	if user:sub(-1) ~= "/" then
		user = user .. "/"
	end
	return user .. "Guides"
end

local function copyFileIfMissing(src, dest)
	if fileExists(dest) or not fileExists(src) then
		return
	end
	local data = GuideSync.ReadFile(src)
	if data then
		GuideSync.WriteFile(dest, data)
	end
end

local function copyTreeIfMissing(src, dest)
	if not NewFileSearch then
		return
	end
	MakeDir(dest)
	local dirs = NewFileSearch(src .. "/*", true)
	while dirs do
		local name = dirs:GetFileName()
		if name ~= "." and name ~= ".." and name ~= ".gitkeep" then
			copyTreeIfMissing(src .. "/" .. name, dest .. "/" .. name)
		end
		if not dirs:NextFile() then
			break
		end
	end
	local files = NewFileSearch(src .. "/*")
	while files do
		local name = files:GetFileName()
		if name ~= ".gitkeep" then
			copyFileIfMissing(src .. "/" .. name, dest .. "/" .. name)
		end
		if not files:NextFile() then
			break
		end
	end
end

function GuideSync.EnsureUserData()
	local dataDir = GuideSync.UserDataDir()
	MakeDir(dataDir)
	MakeDir(dataDir .. "/guides")
	local marker = dataDir .. "/.migrated-from-repo"
	if fileExists(marker) then
		return dataDir
	end
	local root = GuideSync.RepoRoot()
	local legacy = root .. "/tools/guide_sync"
	copyFileIfMissing(legacy .. "/guides.json", dataDir .. "/guides.json")
	copyFileIfMissing(legacy .. "/config.json", dataDir .. "/config.json")
	copyFileIfMissing(legacy .. "/translation_cache.json", dataDir .. "/translation_cache.json")
	copyFileIfMissing(legacy .. "/.progress.txt", dataDir .. "/.progress.txt")
	copyFileIfMissing(legacy .. "/.paste.txt", dataDir .. "/.paste.txt")
	copyFileIfMissing(legacy .. "/sync.log", dataDir .. "/sync.log")
	if not fileExists(dataDir .. "/config.json") then
		copyFileIfMissing(legacy .. "/config.example.json", dataDir .. "/config.json")
	end
	copyTreeIfMissing(root .. "/src/Data/Guides", dataDir .. "/guides")
	GuideSync.WriteFile(marker, "migrated\n")
	return dataDir
end

function GuideSync.GuidesJsonPath()
	return GuideSync.EnsureUserData() .. "/guides.json"
end

function GuideSync.ConfigPath()
	return GuideSync.EnsureUserData() .. "/config.json"
end

function GuideSync.GuideDir(guideId)
	return GuideSync.EnsureUserData() .. "/guides/" .. guideId
end

function GuideSync.ProgressPath()
	return GuideSync.EnsureUserData() .. "/.progress.txt"
end

function GuideSync.PastePath()
	return GuideSync.EnsureUserData() .. "/.paste.txt"
end

function GuideSync.LoadJson(path, default)
	local text = GuideSync.ReadFile(path)
	if not text or text == "" then
		return default
	end
	local data = dkjson.decode(text)
	if data == nil then
		return default
	end
	return data
end

function GuideSync.SaveJson(path, data)
	local text = dkjson.encode(data, { indent = true })
	if not text then
		return false
	end
	return GuideSync.WriteFile(path, text .. "\n")
end

function GuideSync.LoadGuides()
	local data = GuideSync.LoadJson(GuideSync.GuidesJsonPath(), { guides = { } })
	if data.guides then
		return data.guides
	end
	if type(data) == "table" and data[1] then
		return data
	end
	return { }
end

function GuideSync.RenameGuide(guideId, newTitle)
	newTitle = (newTitle or ""):gsub("^%s+", ""):gsub("%s+$", "")
	if not guideId or newTitle == "" then
		return false, "Укажите название гайда"
	end
	local path = GuideSync.GuidesJsonPath()
	local data = GuideSync.LoadJson(path, { guides = { } })
	local guides = data.guides
	if not guides and type(data) == "table" and data[1] then
		guides = data
	end
	if not guides then
		return false, "Не удалось прочитать guides.json"
	end
	local found = false
	for _, item in ipairs(guides) do
		if item.id == guideId then
			item.title = newTitle
			found = true
			break
		end
	end
	if not found then
		return false, "Гайд не найден"
	end
	if data.guides then
		if not GuideSync.SaveJson(path, data) then
			return false, "Не удалось сохранить guides.json"
		end
	else
		if not GuideSync.SaveJson(path, { guides = guides }) then
			return false, "Не удалось сохранить guides.json"
		end
	end
	return true
end

local function loadGuidesDoc()
	local path = GuideSync.GuidesJsonPath()
	local data = GuideSync.LoadJson(path, { guides = { } })
	local guides = data.guides
	if not guides and type(data) == "table" and data[1] then
		guides = data
		data = { guides = guides }
	end
	if not guides then
		return nil, nil, "Не удалось прочитать guides.json"
	end
	data.guides = guides
	return path, data
end

local function saveGuidesDoc(path, data)
	if not GuideSync.SaveJson(path, { guides = data.guides }) then
		return false, "Не удалось сохранить guides.json"
	end
	return true
end

function GuideSync.SetGuidePaused(guideId, paused)
	if not guideId then
		return false, "Гайд не найден"
	end
	local path, data, err = loadGuidesDoc()
	if not path then
		return false, err
	end
	local found = false
	for _, item in ipairs(data.guides) do
		if item.id == guideId then
			item.status = paused and "paused" or "active"
			found = true
			break
		end
	end
	if not found then
		return false, "Гайд не найден"
	end
	return saveGuidesDoc(path, data)
end

function GuideSync.RemoveGuide(guideId)
	if not guideId then
		return false, "Гайд не найден"
	end
	local path, data, err = loadGuidesDoc()
	if not path then
		return false, err
	end
	local kept = { }
	local found = false
	for _, item in ipairs(data.guides) do
		if item.id == guideId then
			found = true
		else
			kept[#kept + 1] = item
		end
	end
	if not found then
		return false, "Гайд не найден"
	end
	data.guides = kept
	local ok, saveErr = saveGuidesDoc(path, data)
	if not ok then
		return false, saveErr
	end
	local dir = GuideSync.GuideDir(guideId)
	os.remove(dir .. "/guide.html")
	os.remove(dir .. "/guide_en.html")
	os.remove(dir .. "/meta.json")
	os.remove(dir .. "/guide.html.bak")
	os.remove(dir .. "/guide_en.html.bak")
	os.remove(dir .. "/meta.json.bak")
	return true
end

function GuideSync.BrowseGuideFile()
	local cli = GuideSync.FindCli()
	if not cli then
		return nil, "Не найден tools/guide_sync или guide_sync.exe"
	end
	local pipe = io.popen(cli .. " browse", "r")
	if not pipe then
		return nil, "Не удалось открыть диалог выбора файла"
	end
	local chosen = pipe:read("*a") or ""
	pipe:close()
	chosen = chosen:gsub("[\r\n]+$", "")
	if chosen:find("[\r\n]") then
		chosen = chosen:match("([^\r\n]+)$") or chosen
		chosen = chosen:gsub("[\r\n]+$", "")
	end
	chosen = chosen:gsub("^%s+", ""):gsub("%s+$", "")
	if chosen == "" then
		return nil
	end
	return chosen
end

function GuideSync.LoadMeta(guideId)
	return GuideSync.LoadJson(GuideSync.GuideDir(guideId) .. "/meta.json", { })
end

function GuideSync.LoadConfig()
	local cfg = GuideSync.LoadJson(GuideSync.ConfigPath(), { })
	cfg.base_url = cfg.base_url or "http://localhost:11434/v1"
	cfg.model = cfg.model or "qwen2.5:14b"
	cfg.api_key = cfg.api_key or ""
	return cfg
end

function GuideSync.SaveConfig(cfg)
	local current = GuideSync.LoadConfig()
	current.base_url = cfg.base_url or current.base_url
	current.model = cfg.model or current.model
	current.api_key = cfg.api_key or ""
	return GuideSync.SaveJson(GuideSync.ConfigPath(), current)
end

function GuideSync.DetectSite(source)
	local lower = (source or ""):lower()
	if lower:find("maxroll.gg", 1, true) then
		return "maxroll"
	elseif lower:find("mobalytics.gg", 1, true) then
		return "mobalytics"
	elseif lower:find("icy-veins.com", 1, true) then
		return "icy-veins"
	elseif lower:find("poe-vault.com", 1, true) or lower:find("poevault", 1, true) then
		return "poe-vault"
	elseif lower:find("pathofexile.com/forum", 1, true) or lower:find("poe-forum", 1, true) then
		return "poe-forum"
	end
	return "other"
end

function GuideSync.MakeId(source)
	local slug = (source or "guide"):lower()
	slug = slug:gsub("^https?://", ""):gsub("[^%w]+", "-"):gsub("^%-", ""):gsub("%-$", "")
	if #slug > 60 then
		slug = slug:sub(-60):gsub("^%-", "")
	end
	if slug == "" then
		slug = "guide"
	end
	local existing = { }
	for _, item in ipairs(GuideSync.LoadGuides()) do
		existing[item.id] = true
	end
	if not existing[slug] then
		return slug
	end
	local n = 2
	while existing[slug .. "-" .. n] do
		n = n + 1
	end
	return slug .. "-" .. n
end

local function quote(arg)
	arg = tostring(arg or "")
	if arg:find('[ \t"]') then
		return '"' .. arg:gsub('"', '\\"') .. '"'
	end
	return arg
end

function GuideSync.FindCli()
	local root = GuideSync.RepoRoot()
	local exeNames = {
		root .. "/guide_sync.exe",
		root .. "/tools/guide_sync/guide_sync.exe",
		root .. "/guide_sync",
		root .. "/tools/guide_sync/guide_sync",
	}
	for _, path in ipairs(exeNames) do
		if fileExists(path) then
			return quote(path), true
		end
	end
	local pyMain = root .. "/tools/guide_sync/__main__.py"
	if fileExists(pyMain) then
		local python = "python"
		if package.config:sub(1, 1) ~= "\\" then
			python = "python3"
		end
		return python .. " " .. quote(pyMain), false
	end
	return nil
end

function GuideSync.BuildCommand(args)
	local cli = GuideSync.FindCli()
	if not cli then
		return nil, "Не найден tools/guide_sync или guide_sync.exe"
	end
	local root = GuideSync.RepoRoot()
	local dataDir = GuideSync.EnsureUserData()
	local parts = { cli, "--root", quote(root), "--data-dir", quote(dataDir) }
	for _, arg in ipairs(args) do
		parts[#parts + 1] = quote(arg)
	end
	return table.concat(parts, " ")
end

local EXIT_MARK = "__GUIDE_SYNC_EXIT:"

function GuideSync.WrapCliCommand(cmd)
	if package.config:sub(1, 1) == "\\" then
		return 'cmd /C "' .. cmd .. ' 2>&1 & echo ' .. EXIT_MARK .. '%ERRORLEVEL%"'
	end
	return cmd .. ' 2>&1; printf "\\n' .. EXIT_MARK .. '%s\\n" $?'
end

local function lastJsonLine(log)
	local last
	for line in ((log or "") .. "\n"):gmatch("(.-)\n") do
		local trimmed = line:gsub("\r", ""):match("^%s*(.-)%s*$")
		if trimmed:sub(1, 1) == "{" and trimmed:sub(-1) == "}" then
			last = trimmed
		end
	end
	return last
end

local function cliErrorMessage(data, log)
	if type(data) == "table" then
		if type(data.error) == "string" and data.error ~= "" then
			return data.error
		end
		if type(data.results) == "table" then
			for _, item in ipairs(data.results) do
				if type(item) == "table" and item.ok == false and item.error then
					local id = item.id and (tostring(item.id) .. ": ") or ""
					return id .. tostring(item.error)
				end
			end
		end
	end
	return log
end

function GuideSync.CheckCliResult(log, exitCode)
	log = (log or ""):gsub("%s+$", "")
	if log == "" then
		return false, "guide_sync не вернул данные"
	end
	local payload = lastJsonLine(log)
	if not payload then
		return false, log
	end
	local data = dkjson.decode(payload)
	if type(data) ~= "table" then
		return false, "Некорректный JSON от guide_sync"
	end
	if data.ok == false or (exitCode and exitCode ~= 0) then
		return false, cliErrorMessage(data, log)
	end
	if exitCode == nil then
		return false, "Не удалось получить код завершения guide_sync"
	end
	return true, log
end

local RUNNER = [[
	local cmd, progressFile = ...
	local function writeProgress(text)
		local f = io.open(progressFile, "w")
		if f then
			f:write(text or "")
			f:close()
		end
	end
	writeProgress("Запуск...")
	local pipe = io.popen(cmd, "r")
	if not pipe then
		writeProgress("Не удалось запустить guide_sync")
		return "", nil
	end
	local lines = { }
	local exitCode
	for line in pipe:lines() do
		line = (line or ""):gsub("\r", "")
		local code = line:match("^__GUIDE_SYNC_EXIT:(%d+)%s*$")
		if code then
			exitCode = tonumber(code)
		else
			lines[#lines + 1] = line
			writeProgress(line)
		end
	end
	pipe:close()
	local log = table.concat(lines, "\n")
	writeProgress(lines[#lines] or "Готово")
	return log, exitCode
]]

function GuideSync.RunBackground(args, callback)
	local cmd, err = GuideSync.BuildCommand(args)
	if not cmd then
		if callback then
			callback(false, err)
		end
		return nil, err
	end
	local progressFile = GuideSync.ProgressPath()
	GuideSync.WriteFile(progressFile, "Запуск...\n")
	local id = LaunchSubScript(RUNNER, "", "", GuideSync.WrapCliCommand(cmd), progressFile)
	if not id then
		if callback then
			callback(false, "Не удалось запустить фоновый поток")
		end
		return nil, "Не удалось запустить фоновый поток"
	end
	launch:RegisterSubScript(id, function(log, exitCode)
		local ok, detail = GuideSync.CheckCliResult(log, exitCode)
		if callback then
			callback(ok, detail)
		end
	end)
	return id
end

function GuideSync.ReadProgress()
	return GuideSync.ReadFile(GuideSync.ProgressPath()) or ""
end

function GuideSync.ParseProgress(text)
	local percent, message
	for line in ((text or "") .. "\n"):gmatch("(.-)\n") do
		local pct, msg = line:gsub("\r", ""):match("^%[%s*(%d+)%%%]%s*(.-)%s*$")
		if pct then
			percent = tonumber(pct)
			message = msg
		end
	end
	return percent, message
end

function GuideSync.OpenGuideHtml(htmlPath)
	if not fileExists(htmlPath) then
		return false, "Гайд ещё не скачан — нажмите «Обновить»"
	end
	local urlPath = slash(htmlPath)
	if urlPath:match("^%a:/") then
		urlPath = "/" .. urlPath
	elseif urlPath:sub(1, 1) ~= "/" then
		urlPath = "/" .. urlPath
	end
	local fileUrl = "file://" .. urlPath
	local candidates = { }
	if package.config:sub(1, 1) == "\\" then
		local pf = os.getenv("ProgramFiles") or "C:/Program Files"
		local pf86 = os.getenv("ProgramFiles(x86)") or "C:/Program Files (x86)"
		local localApp = os.getenv("LOCALAPPDATA") or ""
		candidates = {
			pf86 .. "/Microsoft/Edge/Application/msedge.exe",
			pf .. "/Microsoft/Edge/Application/msedge.exe",
			pf .. "/Google/Chrome/Application/chrome.exe",
			pf86 .. "/Google/Chrome/Application/chrome.exe",
			localApp .. "/Google/Chrome/Application/chrome.exe",
		}
	else
		candidates = {
			"/usr/bin/microsoft-edge",
			"/usr/bin/google-chrome",
			"/usr/bin/chromium",
			"/usr/bin/chromium-browser",
		}
	end
	for _, exe in ipairs(candidates) do
		if fileExists(exe) then
			SpawnProcess(exe, '--app="' .. fileUrl .. '"')
			return true
		end
	end
	local err = OpenURL(fileUrl)
	if err then
		return false, err
	end
	return true
end

function GuideSync.OllamaTagsUrl(baseUrl)
	local url = (baseUrl or ""):gsub("^%s+", ""):gsub("%s+$", ""):gsub("/+$", "")
	if url == "" then
		url = "http://localhost:11434/v1"
	end
	if url:match("/api/tags$") then
		return url
	end
	url = url:gsub("/v1$", "")
	return url .. "/api/tags"
end

function GuideSync.FetchOllamaModels(baseUrl, callback)
	local tagsUrl = GuideSync.OllamaTagsUrl(baseUrl)
	local script = [[
		local url = ...
		local curl = require("lcurl.safe")
		local easy = curl.easy()
		easy:setopt_url(url)
		easy:setopt_timeout(2)
		local body = { }
		easy:setopt_writefunction(function(data)
			body[#body + 1] = data
			return true
		end)
		local _, err = easy:perform()
		local code = easy:getinfo(curl.INFO_RESPONSE_CODE)
		easy:close()
		if err then
			return false, err:msg()
		end
		if code ~= 200 then
			return false, "HTTP " .. tostring(code)
		end
		return true, table.concat(body)
	]]
	local id = LaunchSubScript(script, "", "", tagsUrl)
	if not id then
		if callback then
			callback(false, "Не удалось запросить список моделей")
		end
		return
	end
	launch:RegisterSubScript(id, function(ok, detail)
		if not callback then
			return
		end
		if not ok then
			callback(false, detail)
			return
		end
		local data = dkjson.decode(detail or "")
		if type(data) ~= "table" or type(data.models) ~= "table" then
			callback(false, "Некорректный ответ Ollama")
			return
		end
		local names = { }
		local seen = { }
		for _, item in ipairs(data.models) do
			local name = type(item) == "table" and (item.name or item.model) or item
			if type(name) == "string" and name ~= "" and not seen[name] then
				seen[name] = true
				names[#names + 1] = name
			end
		end
		table.sort(names)
		callback(true, names)
	end)
end

function GuideSync.CheckOllama(callback)
	local script = [[
		local curl = require("lcurl.safe")
		local easy = curl.easy()
		easy:setopt_url("http://127.0.0.1:11434/api/tags")
		easy:setopt_timeout(3)
		local body = { }
		easy:setopt_writefunction(function(data)
			body[#body + 1] = data
			return true
		end)
		local _, err = easy:perform()
		local code = easy:getinfo(curl.INFO_RESPONSE_CODE)
		easy:close()
		if err then
			return false, err:msg()
		end
		if code ~= 200 then
			return false, "HTTP " .. tostring(code)
		end
		return true, table.concat(body)
	]]
	local id = LaunchSubScript(script, "", "", "")
	if not id then
		if callback then
			callback(false, "Не удалось проверить Ollama")
		end
		return
	end
	launch:RegisterSubScript(id, function(ok, detail)
		if callback then
			callback(ok, detail)
		end
	end)
end

function GuideSync.OpenOllamaInstall()
	OpenURL("https://ollama.com/download")
end

return GuideSync
