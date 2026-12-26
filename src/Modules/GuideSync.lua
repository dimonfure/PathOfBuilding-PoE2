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
	{ id = "other", label = "Other" },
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
	if Utf8Fs and Utf8Fs.Exists then
		return Utf8Fs.Exists(path)
	end
	return false
end

local function dirExists(path)
	if NewFileSearch then
		if NewFileSearch(path, true) or NewFileSearch(path .. "/*") or NewFileSearch(path .. "/*", true) then
			return true
		end
		local parent, name = path:match("^(.*)/([^/]+)$")
		if parent and name then
			local handle = NewFileSearch(parent .. "/*", true)
			while handle do
				if handle:GetFileName() == name then
					return true
				end
				if not handle:NextFile() then
					break
				end
			end
		end
	end
	return fileExists(path)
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

-- launch:DownloadPage passes { header, body }, not a raw string.
local function extractBody(resp)
	if type(resp) == "table" then
		return resp.body
	end
	return resp
end

local function decodeJson(text)
	if type(text) ~= "string" or text == "" then
		return nil
	end
	local ok, data = pcall(dkjson.decode, text)
	if ok then
		return data
	end
	return nil
end

local cachedRepoRoot

function GuideSync.RepoRoot()
	if cachedRepoRoot then
		return cachedRepoRoot
	end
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
				cachedRepoRoot = root
			else
				cachedRepoRoot = slash(root .. "/..")
			end
			return cachedRepoRoot
		end
	end
	cachedRepoRoot = script:match("^(.*)/[^/]+$") or script
	return cachedRepoRoot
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

function GuideSync.PastePath(guideId)
	local safeId = tostring(guideId or "guide"):gsub("[^%w%-_]", "-")
	if safeId == "" then
		safeId = "guide"
	end
	-- Unique per guide. The ".paste.txt" suffix lets guide_sync treat the file as text
	-- and copy it into <guide>/source.txt.
	return GuideSync.EnsureUserData() .. "/.paste-" .. safeId .. ".paste.txt"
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
		return false, "Enter a guide title"
	end
	local path = GuideSync.GuidesJsonPath()
	local data = GuideSync.LoadJson(path, { guides = { } })
	local guides = data.guides
	if not guides and type(data) == "table" and data[1] then
		guides = data
	end
	if not guides then
		return false, "Could not read guides.json"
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
		return false, "Guide not found"
	end
	if data.guides then
		if not GuideSync.SaveJson(path, data) then
			return false, "Could not save guides.json"
		end
	else
		if not GuideSync.SaveJson(path, { guides = guides }) then
			return false, "Could not save guides.json"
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
		return nil, nil, "Could not read guides.json"
	end
	data.guides = guides
	return path, data
end

local function saveGuidesDoc(path, data)
	if not GuideSync.SaveJson(path, { guides = data.guides }) then
		return false, "Could not save guides.json"
	end
	return true
end

function GuideSync.SetGuidePaused(guideId, paused)
	if not guideId then
		return false, "Guide not found"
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
		return false, "Guide not found"
	end
	return saveGuidesDoc(path, data)
end

local function nativePath(path)
	if Utf8Fs and Utf8Fs.NativePath then
		return Utf8Fs.NativePath(path)
	end
	return path
end

local function removeTree(path)
	path = slash(path or "")
	if path == "" then
		return
	end
	if NewFileSearch then
		local dirs = NewFileSearch(path .. "/*", true)
		while dirs do
			local name = dirs:GetFileName()
			if name ~= "." and name ~= ".." then
				removeTree(path .. "/" .. name)
			end
			if not dirs:NextFile() then
				break
			end
		end
		local files = NewFileSearch(path .. "/*")
		while files do
			local name = files:GetFileName()
			if name ~= "." and name ~= ".." then
				os.remove(path .. "/" .. name)
			end
			if not files:NextFile() then
				break
			end
		end
	end
	os.remove(path)
	if package.config:sub(1, 1) == "\\" then
		local winPath = nativePath(path):gsub("/", "\\"):gsub('"', "")
		os.execute('cmd /C rmdir /s /q "' .. winPath .. '"')
	else
		os.execute("rm -rf '" .. path:gsub("'", "'\\''") .. "'")
	end
end

function GuideSync.ExportJsonPath(guideId)
	return GuideSync.EnsureUserData() .. "/" .. tostring(guideId) .. ".json"
end

local function leftoversGone(guideId)
	return not dirExists(GuideSync.GuideDir(guideId)) and not fileExists(GuideSync.ExportJsonPath(guideId))
end

function GuideSync.RunCliSync(args)
	local cmd, err = GuideSync.BuildCommand(args, "remove")
	if not cmd then
		return false, err
	end
	local pipe = io.popen(GuideSync.WrapCliCommand(cmd), "r")
	if not pipe then
		return false, "Could not start guide_sync"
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
		end
	end
	pipe:close()
	return GuideSync.CheckCliResult(table.concat(lines, "\n"), exitCode)
end

local function rebuildBrowserExtension()
	GuideSync.RunCliSync({ "rebuild-extension" })
end

function GuideSync.RemoveGuide(guideId)
	if not guideId then
		return false, "Guide not found"
	end
	local cliOk, cliDetail = GuideSync.RunCliSync({ "remove", "--id", guideId })
	if cliOk and leftoversGone(guideId) then
		return true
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
	if found then
		data.guides = kept
		local ok, saveErr = saveGuidesDoc(path, data)
		if not ok then
			return false, saveErr
		end
	elseif not cliOk then
		return false, cliDetail or "Guide not found"
	end
	removeTree(GuideSync.GuideDir(guideId))
	os.remove(GuideSync.PastePath(guideId))
	os.remove(GuideSync.ExportJsonPath(guideId))
	rebuildBrowserExtension()
	if leftoversGone(guideId) then
		return true
	end
	return false, "Не удалось полностью удалить гайд: папка или файл перевода остались на диске"
end

function GuideSync.BrowseGuideFile()
	local cli = GuideSync.FindCli()
	if not cli then
		return nil, "Could not find tools/guide_sync or guide_sync.exe"
	end
	local pipe = io.popen(GuideSync.ShellCommand(cli .. " browse"), "r")
	if not pipe then
		return nil, "Could not open the file picker"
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
	if package.config:sub(1, 1) == "\\" then
		-- Always quote. cmd.exe still expands %VAR% inside quotes, so double them.
		arg = arg:gsub("%%", "%%%%"):gsub('"', '""')
		return '"' .. arg .. '"'
	end
	return "'" .. arg:gsub("'", "'\\''") .. "'"
end

local ffiOk, ffi = pcall(require, "ffi")
local acpReady = false

local function toAnsi(text)
	if package.config:sub(1, 1) ~= "\\" or type(text) ~= "string" or text == "" then
		return text
	end
	if not ffiOk then
		return text
	end
	if not acpReady then
		pcall(ffi.cdef, [[
			int __stdcall MultiByteToWideChar(unsigned int CodePage, unsigned long dwFlags, const char *lpMultiByteStr, int cbMultiByte, wchar_t *lpWideCharStr, int cchWideChar);
			int __stdcall WideCharToMultiByte(unsigned int CodePage, unsigned long dwFlags, const wchar_t *lpWideCharStr, int cchWideChar, char *lpMultiByteStr, int cbMultiByte, const char *lpDefaultChar, int *lpUsedDefaultChar);
		]])
		acpReady = true
	end
	local CP_UTF8, CP_ACP = 65001, 0
	local wlen = ffi.C.MultiByteToWideChar(CP_UTF8, 0, text, #text, nil, 0)
	if wlen <= 0 then
		return text
	end
	local wide = ffi.new("wchar_t[?]", wlen + 1)
	ffi.C.MultiByteToWideChar(CP_UTF8, 0, text, #text, wide, wlen)
	local alen = ffi.C.WideCharToMultiByte(CP_ACP, 0, wide, wlen, nil, 0, nil, nil)
	if alen <= 0 then
		return text
	end
	local ansi = ffi.new("char[?]", alen + 1)
	ffi.C.WideCharToMultiByte(CP_ACP, 0, wide, wlen, ansi, alen, nil, nil)
	return ffi.string(ansi, alen)
end

function GuideSync.ShellCommand(cmd)
	return toAnsi(cmd)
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

function GuideSync.BuildCommand(args, tag)
	local cli = GuideSync.FindCli()
	if not cli then
		return nil, "Could not find tools/guide_sync or guide_sync.exe"
	end
	local root = GuideSync.RepoRoot()
	local dataDir = GuideSync.EnsureUserData()
	local argv = { "--root", root, "--data-dir", dataDir }
	for _, arg in ipairs(args) do
		argv[#argv + 1] = tostring(arg)
	end
	-- A tagged command (open) can run while a sync is still reading its own file.
	local argsFile = dataDir .. "/.cli-args" .. (tag and ("-" .. tag) or "") .. ".json"
	if not GuideSync.SaveJson(argsFile, argv) then
		return nil, "Could not write guide_sync arguments"
	end
	-- User URLs and paths stay in a UTF-8 JSON file so cmd.exe cannot split on & | < >.
	return cli .. " --args-file " .. quote(argsFile)
end

local EXIT_MARK = "__GUIDE_SYNC_EXIT:"

function GuideSync.WrapCliCommand(cmd)
	if package.config:sub(1, 1) == "\\" then
		return GuideSync.ShellCommand('cmd /C "' .. cmd .. ' 2>&1 & echo ' .. EXIT_MARK .. '%ERRORLEVEL%"')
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
		return false, "guide_sync returned no data"
	end
	local payload = lastJsonLine(log)
	if not payload then
		return false, log
	end
	local data = dkjson.decode(payload)
	if type(data) ~= "table" then
		return false, "Invalid JSON from guide_sync"
	end
	if data.ok == false or (exitCode and exitCode ~= 0) then
		return false, cliErrorMessage(data, log)
	end
	if exitCode == nil then
		return false, "Could not read the guide_sync exit code"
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
	writeProgress("Starting...")
	local pipe = io.popen(cmd, "r")
	if not pipe then
		writeProgress("Could not start guide_sync")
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
	writeProgress(lines[#lines] or "Done")
	return log, exitCode
]]

function GuideSync.LastResult(log)
	local payload = lastJsonLine(log)
	local data = payload and dkjson.decode(payload)
	return type(data) == "table" and data or nil
end

-- opts.tag and opts.progressFile keep a quick command (open) from touching the
-- arguments and progress bar of a sync that is still running.
function GuideSync.RunBackground(args, callback, opts)
	opts = opts or { }
	local cmd, err = GuideSync.BuildCommand(args, opts.tag)
	if not cmd then
		if callback then
			callback(false, err)
		end
		return nil, err
	end
	local progressFile = opts.progressFile or GuideSync.ProgressPath()
	GuideSync.WriteFile(progressFile, "Starting...\n")
	local id = LaunchSubScript(RUNNER, "", "", GuideSync.WrapCliCommand(cmd), progressFile)
	if not id then
		if callback then
			callback(false, "Could not start the background worker")
		end
		return nil, "Could not start the background worker"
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

function GuideSync.TranslateProgress(message)
	message = tostring(message or "")
	if message == "" then
		return message
	end
	local id = message:match("^check (.+)$")
	if id then
		return "Checking " .. id
	end
	id = message:match("^sync (.+): fetch$")
	if id then
		return "Fetching " .. id
	end
	local cur, total = message:match("^translate block (%d+)/(%d+)$")
	if cur then
		return "Translating block " .. cur .. "/" .. total
	end
	local mapped = {
		["unchanged (ETag)"] = "Unchanged (ETag)",
		["metadata compared"] = "Metadata compared",
		["unchanged, skip translation"] = "Unchanged, skip translation",
		["write english original"] = "Writing English original",
		["done"] = "Done",
		["split blocks"] = "Splitting blocks",
		["collect segments"] = "Collecting guide text",
		["unload model"] = "Freeing GPU memory",
		["write output"] = "Writing output",
		["Starting..."] = "Starting...",
		["Done"] = "Done",
	}
	return mapped[message] or message
end

function GuideSync.IsWebSource(source)
	return type(source) == "string" and source:lower():match("^https?://") ~= nil
end

function GuideSync.OpenGuideHtml(htmlPath)
	if not fileExists(htmlPath) then
		return false, "Guide is not downloaded yet — click Update"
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
			callback(false, "Could not request the model list")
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
		local data = decodeJson(detail or "")
		if type(data) ~= "table" or type(data.models) ~= "table" then
			callback(false, "Invalid Ollama response")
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

function GuideSync.CheckOllama(callback, baseUrl)
	local tagsUrl = GuideSync.OllamaTagsUrl(baseUrl or GuideSync.LoadConfig().base_url)
	local script = [[
		local url = ...
		local curl = require("lcurl.safe")
		local easy = curl.easy()
		easy:setopt_url(url)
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
	local id = LaunchSubScript(script, "", "", tagsUrl)
	if not id then
		if callback then
			callback(false, "Could not check Ollama")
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

local FORK_RELEASES_LATEST = "https://api.github.com/repos/dimonfure/RuPathOfBuilding-PoE2/releases/latest"
local FORK_RELEASES_LIST = "https://api.github.com/repos/dimonfure/RuPathOfBuilding-PoE2/releases"
local CLI_EXE_NAME = "guide_sync.exe"
local CLI_SHA_NAME = "guide_sync.exe.sha256"

local function parseSha256(text)
	for line in tostring(text or ""):gmatch("[^\r\n]+") do
		local token = line:match("^%s*(%x+)")
		if token and #token == 64 then
			return token:lower()
		end
	end
	return nil
end

function GuideSync.CliExePath()
	local root = GuideSync.RepoRoot()
	local candidates = {
		root .. "/tools/guide_sync/" .. CLI_EXE_NAME,
		root .. "/" .. CLI_EXE_NAME,
	}
	for _, path in ipairs(candidates) do
		if fileExists(path) then
			return path
		end
	end
	if fileExists(root .. "/tools/guide_sync/__main__.py") or fileExists(root .. "/tools/guide_sync/build_exe.ps1") then
		MakeDir(root .. "/tools/guide_sync")
		return root .. "/tools/guide_sync/" .. CLI_EXE_NAME
	end
	return root .. "/" .. CLI_EXE_NAME
end

local function findReleaseAsset(release, name)
	if type(release) ~= "table" or type(release.assets) ~= "table" then
		return nil
	end
	for _, asset in ipairs(release.assets) do
		if asset.name == name then
			return asset
		end
	end
	return nil
end

local function pickRelease(latest, list)
	if findReleaseAsset(latest, CLI_EXE_NAME) then
		return latest
	end
	if type(list) == "table" then
		for _, release in ipairs(list) do
			if findReleaseAsset(release, CLI_EXE_NAME) then
				return release
			end
		end
	end
	return nil
end

local function finishCliUpdate(callback, ok, message)
	if callback then
		callback(ok, message)
	end
end

-- launch:DownloadPage concatenates the body in Lua and returns it through
-- LaunchSubScript, which truncates binary data at the first zero byte.
local function downloadBinaryFile(url, dest, callback)
	if not LaunchSubScript or not launch then
		if callback then
			callback(false, "Could not download guide_sync.exe")
		end
		return
	end
	local script = [[
		local url, tmp, connectionProtocol, proxyURL, noSSL = ...
		local file, openErr = io.open(tmp, "wb")
		if not file then
			return false, openErr or "Could not write a temporary guide_sync.exe"
		end
		local curl = require("lcurl.safe")
		local easy = curl.easy()
		easy:setopt_url(url)
		easy:setopt(curl.OPT_FOLLOWLOCATION, 1)
		easy:setopt(curl.OPT_USERAGENT, "Path of Building")
		easy:setopt(curl.OPT_CONNECTTIMEOUT, 15)
		easy:setopt(curl.OPT_TIMEOUT, 120)
		if connectionProtocol then
			easy:setopt(curl.OPT_IPRESOLVE, connectionProtocol)
		end
		if proxyURL then
			easy:setopt(curl.OPT_PROXY, proxyURL)
		end
		if noSSL then
			easy:setopt(curl.OPT_SSL_VERIFYPEER, 0)
			easy:setopt(curl.OPT_SSL_VERIFYHOST, 0)
		end
		easy:setopt_writefunction(function(data)
			local wrote, writeErr = file:write(data)
			if not wrote then
				return nil, writeErr
			end
			return true
		end)
		local _, err = easy:perform()
		local code = easy:getinfo(curl.INFO_RESPONSE_CODE)
		easy:close()
		local closed, closeErr = file:close()
		if err then
			os.remove(tmp)
			return false, err:msg()
		end
		if not closed then
			os.remove(tmp)
			return false, closeErr or "Could not write a temporary guide_sync.exe"
		end
		if code ~= 200 then
			os.remove(tmp)
			return false, "Response code: " .. tostring(code)
		end
		return true, ""
	]]
	local id = LaunchSubScript(script, "", "", url, dest, launch.connectionProtocol, launch.proxyURL, launch.noSSL or false)
	if not id then
		if callback then
			callback(false, "Could not download guide_sync.exe")
		end
		return
	end
	launch:RegisterSubScript(id, function(ok, detail)
		if callback then
			callback(ok and true or false, detail)
		end
	end)
end

-- silent=true: never interrupt the user when offline or when the fork has no release.
function GuideSync.MaybeUpdateCli(silent, callback)
	if not launch or not launch.DownloadPage then
		finishCliUpdate(callback, false, "Could not check guide_sync.exe updates")
		return
	end
	launch:DownloadPage(FORK_RELEASES_LATEST, function(resp, errMsg)
		local body = extractBody(resp)
		local latest = (not errMsg and body) and decodeJson(body) or nil
		local function withRelease(release)
			if not release then
				finishCliUpdate(callback, true, silent and "" or "No guide_sync.exe release is published yet")
				return
			end
			local exeAsset = findReleaseAsset(release, CLI_EXE_NAME)
			local shaAsset = findReleaseAsset(release, CLI_SHA_NAME)
			if not exeAsset or not shaAsset then
				finishCliUpdate(callback, true, silent and "" or "Release is missing guide_sync.exe or its SHA-256 file")
				return
			end
			launch:DownloadPage(shaAsset.browser_download_url, function(shaResp, shaErr)
				local shaBody = extractBody(shaResp)
				if shaErr or not shaBody then
					finishCliUpdate(callback, silent and true or false, silent and "" or ("Could not download guide_sync.exe.sha256: " .. tostring(shaErr)))
					return
				end
				local remoteHash = parseSha256(shaBody)
				if not remoteHash then
					finishCliUpdate(callback, silent and true or false, silent and "" or "Release SHA-256 file is invalid")
					return
				end
				local dest = GuideSync.CliExePath()
				local localData = fileExists(dest) and GuideSync.ReadFile(dest) or nil
				local sha2 = require("sha2")
				if localData and sha2.sha256(localData) == remoteHash then
					finishCliUpdate(callback, true, silent and "" or "guide_sync.exe is already up to date")
					return
				end
				local tmp = dest .. ".tmp"
				local backup = dest .. ".bak"
				downloadBinaryFile(exeAsset.browser_download_url, tmp, function(ok, exeErr)
					if not ok then
						os.remove(tmp)
						finishCliUpdate(callback, silent and true or false, silent and "" or ("Could not download guide_sync.exe: " .. tostring(exeErr)))
						return
					end
					local exeBody = GuideSync.ReadFile(tmp)
					if not exeBody or exeBody == "" then
						os.remove(tmp)
						finishCliUpdate(callback, false, "Could not write a temporary guide_sync.exe")
						return
					end
					if sha2.sha256(exeBody) ~= remoteHash then
						os.remove(tmp)
						finishCliUpdate(callback, false, "Downloaded guide_sync.exe failed the SHA-256 check")
						return
					end
					if fileExists(dest) then
						os.remove(backup)
						local current = GuideSync.ReadFile(dest)
						if current then
							GuideSync.WriteFile(backup, current)
						end
					end
					os.remove(dest)
					local renamed = os.rename(tmp, dest)
					if not renamed then
						if fileExists(backup) then
							local old = GuideSync.ReadFile(backup)
							if old then
								GuideSync.WriteFile(dest, old)
							end
						end
						os.remove(tmp)
						finishCliUpdate(callback, false, "Could not replace guide_sync.exe")
						return
					end
					GuideSync.WriteFile(dest:gsub("%.exe$", ".exe.sha256"), remoteHash .. "  " .. CLI_EXE_NAME .. "\n")
					finishCliUpdate(callback, true, "guide_sync.exe updated")
				end)
			end)
		end
		if latest and findReleaseAsset(latest, CLI_EXE_NAME) then
			withRelease(latest)
			return
		end
		launch:DownloadPage(FORK_RELEASES_LIST, function(listResp, listErr)
			local listBody = extractBody(listResp)
			if listErr then
				finishCliUpdate(callback, true, silent and "" or ("Could not check GitHub Releases: " .. tostring(listErr or errMsg)))
				return
			end
			local list = listBody and decodeJson(listBody) or nil
			withRelease(pickRelease(latest, list))
		end)
	end)
end

return GuideSync
