-- Path of Building
--
-- Module: Guides Tab
-- Local catalogue of translated PoE 2 guides.
--
local ipairs = ipairs
local t_insert = table.insert
local GuideSync = LoadModule("Modules/GuideSync")

---@class GuidesTab: ControlHost, Control
local GuidesTabClass = newClass("GuidesTab", "ControlHost", "Control")

local function trim(text)
	return (text or ""):gsub("^%s+", ""):gsub("%s+$", "")
end

function GuidesTabClass:GuidesTab(build)
	self:ControlHost()
	self:Control()
	self.build = build
	self.site = "maxroll"
	self.guides = { }
	self.filtered = { }
	self.progress = ""
	self.busy = false
	self.changedText = ""

	local prev
	for i, site in ipairs(GuideSync.sites) do
		local id = "site" .. site.id
		self.controls[id] = new("ButtonControl"):ButtonControl(
			prev and { "LEFT", prev, "RIGHT" } or { "TOPLEFT", self, "TOPLEFT" },
			{ prev and 4 or 8, prev and 0 or 8, 100, 20 },
			site.label,
			function()
				self.site = site.id
				self:RefreshList()
			end
		)
		self.controls[id].locked = function()
			return self.site == site.id
		end
		prev = self.controls[id]
	end

	self.controls.add = new("ButtonControl"):ButtonControl({ "LEFT", prev, "RIGHT" }, { 8, 0, 28, 20 }, "+", function()
		self:OpenAddPopup()
	end)
	self.controls.refresh = new("ButtonControl"):ButtonControl({ "LEFT", self.controls.add, "RIGHT" }, { 4, 0, 90, 20 }, "Обновить", function()
		self:RunUpdate()
	end)
	self.controls.settings = new("ButtonControl"):ButtonControl({ "LEFT", self.controls.refresh, "RIGHT" }, { 4, 0, 160, 20 }, "Настройки перевода", function()
		self:OpenSettingsPopup()
	end)

	self.controls.changed = new("LabelControl"):LabelControl({ "TOPLEFT", self, "TOPLEFT" }, { 8, 36, 0, 32 }, function()
		return self.changedText
	end)
	self.controls.changed.width = function()
		return self.width - 16
	end

	self.controls.guideList = new("ListControl"):ListControl({ "TOPLEFT", self, "TOPLEFT" }, { 8, 72, 0, 0 }, 18, "VERTICAL", false, self.filtered)
	self.controls.guideList.width = function()
		return math.max(280, math.floor(self.width * 0.42))
	end
	self.controls.guideList.height = function()
		return self.height - 140
	end
	self.controls.guideList.GetRowValue = function(_, column, _, value)
		if column ~= 1 or not value then
			return ""
		end
		local title = value.meta and value.meta.title or value.id
		local mark = value.status == "paused" and "^x7F7F7F" or "^7"
		local queued = (not value.meta or not value.meta.title) and " [очередь]" or ""
		return mark .. title .. queued
	end
	self.controls.guideList.OnSelect = function(_, _, value)
		self.selected = value
		self:UpdateChangedBanner()
	end

	self.controls.open = new("ButtonControl"):ButtonControl({ "TOPLEFT", self.controls.guideList, "TOPRIGHT" }, { 12, 0, 140, 20 }, "Открыть гайд", function()
		self:OpenSelected()
	end)
	self.controls.importBuild = new("ButtonControl"):ButtonControl({ "TOPLEFT", self.controls.open, "BOTTOMLEFT" }, { 0, 6, 160, 20 }, "Импортировать билд", function()
		self:ImportSelectedBuild()
	end)
	self.controls.pause = new("ButtonControl"):ButtonControl({ "TOPLEFT", self.controls.importBuild, "BOTTOMLEFT" }, { 0, 6, 100, 20 }, function()
		if self.selected and self.selected.status == "paused" then
			return "Продолжить"
		end
		return "Пауза"
	end, function()
		self:TogglePause()
	end)
	self.controls.delete = new("ButtonControl"):ButtonControl({ "LEFT", self.controls.pause, "RIGHT" }, { 4, 0, 90, 20 }, "Удалить", function()
		self:DeleteSelected()
	end)
	self.controls.export = new("ButtonControl"):ButtonControl({ "TOPLEFT", self.controls.pause, "BOTTOMLEFT" }, { 0, 6, 100, 20 }, "Экспорт", function()
		self:OpenPackPopup(true)
	end)
	self.controls.importPack = new("ButtonControl"):ButtonControl({ "LEFT", self.controls.export, "RIGHT" }, { 4, 0, 90, 20 }, "Импорт", function()
		self:OpenPackPopup(false)
	end)
	self.controls.detail = new("LabelControl"):LabelControl({ "TOPLEFT", self.controls.export, "BOTTOMLEFT" }, { 0, 10, 0, 80 }, function()
		return self:DetailText()
	end)
	self.controls.detail.width = function()
		return self.width - self.controls.guideList.width - 32
	end
	self.controls.progress = new("LabelControl"):LabelControl({ "BOTTOMLEFT", self, "BOTTOMLEFT" }, { 8, -8, 0, 32 }, function()
		return self.progress ~= "" and ("^7" .. self.progress) or ""
	end)
	self.controls.progress.width = function()
		return self.width - 16
	end

	self:RefreshList()
	return self
end

function GuidesTabClass:RefreshList()
	wipeTable(self.guides)
	wipeTable(self.filtered)
	for _, item in ipairs(GuideSync.LoadGuides()) do
		item.meta = GuideSync.LoadMeta(item.id)
		t_insert(self.guides, item)
		if item.site == self.site then
			t_insert(self.filtered, item)
		end
	end
	self.controls.guideList.list = self.filtered
	if self.selected then
		local keep
		for _, item in ipairs(self.filtered) do
			if item.id == self.selected.id then
				keep = item
				break
			end
		end
		self.selected = keep
	end
	if not self.selected then
		self.selected = self.filtered[1]
		self.controls.guideList.selIndex = self.selected and 1 or nil
		self.controls.guideList.selValue = self.selected
	end
	self:UpdateChangedBanner()
end

function GuidesTabClass:UpdateChangedBanner()
	local newest
	for _, item in ipairs(self.guides) do
		local meta = item.meta or { }
		if meta.what_changed and meta.what_changed ~= "" then
			if not newest or tostring(meta.updated or "") > tostring(newest.updated or "") then
				newest = meta
			end
		end
	end
	if newest then
		self.changedText = "^xE0C070Что изменилось^7  " .. tostring(newest.updated or "") .. "  —  " .. tostring(newest.what_changed)
	else
		self.changedText = ""
	end
end

function GuidesTabClass:DetailText()
	local item = self.selected
	if not item then
		return "^x7F7F7FНет гайдов для этого сайта"
	end
	local meta = item.meta or { }
	local lines = {
		"^7" .. (meta.title or item.id),
		"Источник: " .. tostring(item.source or meta.source or ""),
		"Статус: " .. (item.status == "paused" and "пауза" or "активен"),
		"Дата: " .. tostring(meta.updated or item.updated or "нет"),
	}
	if meta.pob_url or meta.planner_url or meta.pob_code then
		t_insert(lines, "Есть ссылка или код билда")
	end
	return table.concat(lines, "\n")
end

function GuidesTabClass:SetBusy(busy, text)
	self.busy = busy
	self.progress = text or self.progress
	self.controls.refresh.enabled = not busy
	self.controls.add.enabled = not busy
end

function GuidesTabClass:RunCli(args, doneText)
	if self.busy then
		return
	end
	self:SetBusy(true, "Запуск guide_sync...")
	GuideSync.RunBackground(args, function(ok, log)
		self:SetBusy(false, ok and (doneText or "Готово") or ("Ошибка: " .. tostring(log or "")))
		self:RefreshList()
	end)
end

function GuidesTabClass:EnglishUi()
	return L10n and L10n.lang == "en"
end

function GuidesTabClass:RunUpdate()
	if self:EnglishUi() then
		self:RunCli({ "--no-translate", "sync" }, "Обновление завершено")
	else
		self:RunCli({ "sync" }, "Обновление завершено")
	end
end

function GuidesTabClass:OpenSelected()
	if not self.selected then
		return
	end
	local name = self:EnglishUi() and "/guide_en.html" or "/guide.html"
	local path = GuideSync.GuideDir(self.selected.id) .. name
	local ok, err = GuideSync.OpenGuideHtml(path)
	if not ok then
		self.progress = err or "Не удалось открыть гайд"
	end
end

function GuidesTabClass:ImportSelectedBuild()
	if not self.selected then
		return
	end
	local meta = self.selected.meta or GuideSync.LoadMeta(self.selected.id)
	local code = meta.pob_code
	local url = meta.pob_url or meta.planner_url
	if type(code) == "string" and code ~= "" then
		self.build.viewMode = "IMPORT"
		self.build.importTab.controls.importCodeIn:SetText(code, true)
		self.build.importTab:SelectControl(self.build.importTab.controls.importCodeIn)
		return
	end
	if type(url) == "string" and url ~= "" then
		if url:find("pobb.in", 1, true) or url:find("pastebin.com", 1, true) or url:find("poe.ninja", 1, true) or url:find("maxroll.gg", 1, true) then
			self.build.viewMode = "IMPORT"
			self.build.importTab.controls.importCodeIn:SetText(url, true)
			self.build.importTab:SelectControl(self.build.importTab.controls.importCodeIn)
		else
			OpenURL(url)
		end
		return
	end
	self.progress = "В meta.json нет ссылки или кода билда"
end

function GuidesTabClass:TogglePause()
	if not self.selected then
		return
	end
	local args = { "pause", "--id", self.selected.id }
	if self.selected.status == "paused" then
		t_insert(args, "--resume")
	end
	self:RunCli(args, "Статус обновлён")
end

function GuidesTabClass:DeleteSelected()
	if not self.selected then
		return
	end
	local id = self.selected.id
	main:OpenConfirmPopup("Удалить гайд", "Удалить гайд " .. id .. "?", "Удалить", function()
		if self.busy then
			return
		end
		self:SetBusy(true, "Удаление гайда...")
		GuideSync.RunBackground({ "remove", "--id", id }, function(ok, log)
			if ok then
				local dir = GuideSync.GuideDir(id)
				os.remove(dir .. "/guide.html")
				os.remove(dir .. "/guide_en.html")
				os.remove(dir .. "/meta.json")
				os.remove(dir .. "/guide.html.bak")
				os.remove(dir .. "/guide_en.html.bak")
				os.remove(dir .. "/meta.json.bak")
			end
			self:SetBusy(false, ok and "Гайд удалён" or ("Ошибка: " .. tostring(log or "")))
			self:RefreshList()
		end)
	end)
end

function GuidesTabClass:OpenPackPopup(isExport)
	if not self.selected then
		return
	end
	local controls = { }
	controls.label = new("LabelControl"):LabelControl(nil, { 0, 20, 0, 16 }, isExport and "^7Путь к файлу экспорта (.json или .zip):" or "^7Путь к файлу импорта (.json или .zip):")
	controls.path = new("EditControl"):EditControl(nil, { 0, 42, 420, 20 }, GuideSync.RepoRoot() .. "/" .. self.selected.id .. ".json", nil, nil, nil, nil)
	controls.ok = new("ButtonControl"):ButtonControl(nil, { -70, 74, 80, 20 }, isExport and "Экспорт" or "Импорт", function()
		local path = trim(controls.path.buf)
		main:ClosePopup()
		if path == "" then
			return
		end
		if isExport then
			self:RunCli({ "export", "--id", self.selected.id, "--out", path }, "Экспорт завершён")
		else
			self:RunCli({ "import", "--id", self.selected.id, "--src", path }, "Импорт завершён")
		end
	end)
	controls.cancel = new("ButtonControl"):ButtonControl(nil, { 70, 74, 80, 20 }, "Отмена", function()
		main:ClosePopup()
	end)
	main:OpenPopup(460, 110, isExport and "Экспорт перевода" or "Импорт перевода", controls, "ok", "path", "cancel")
end

function GuidesTabClass:OpenAddPopup()
	local controls = { }
	controls.urlLabel = new("LabelControl"):LabelControl(nil, { 0, 18, 0, 16 }, "^7URL гайда:")
	controls.url = new("EditControl"):EditControl(nil, { 0, 36, 460, 20 }, "", nil, nil, nil, nil)
	controls.fileLabel = new("LabelControl"):LabelControl(nil, { 0, 62, 0, 16 }, "^7Локальный файл .html / .mhtml:")
	controls.file = new("EditControl"):EditControl(nil, { 0, 80, 460, 20 }, "", nil, nil, nil, nil)
	controls.textLabel = new("LabelControl"):LabelControl(nil, { 0, 106, 0, 16 }, "^7Или вставьте текст:")
	controls.text = new("EditControl"):EditControl(nil, { 0, 124, 460, 80 }, "", nil, "^%C\t\n", nil, nil, nil, true)
	controls.now = new("ButtonControl"):ButtonControl(nil, { -90, 220, 140, 20 }, "Перевести сейчас", function()
		self:SubmitAdd(controls, true)
	end)
	controls.queue = new("ButtonControl"):ButtonControl(nil, { 70, 220, 120, 20 }, "В очередь", function()
		self:SubmitAdd(controls, false)
	end)
	controls.cancel = new("ButtonControl"):ButtonControl(nil, { 200, 220, 80, 20 }, "Отмена", function()
		main:ClosePopup()
	end)
	main:OpenPopup(500, 260, "Добавить гайд", controls, "now", "url", "cancel")
end

function GuidesTabClass:SubmitAdd(controls, translateNow)
	local url = trim(controls.url.buf)
	local file = trim(controls.file.buf)
	local text = trim(controls.text.buf)
	main:ClosePopup()
	if url == "" and file == "" and text == "" then
		self.progress = "Укажите URL, файл или текст"
		return
	end
	local source = url ~= "" and url or (file ~= "" and file or "pasted-text")
	local site = url ~= "" and GuideSync.DetectSite(url) or self.site
	local id = GuideSync.MakeId(source)
	local addArgs = { "add", "--id", id, "--site", site }
	local pastedPath
	if url ~= "" then
		t_insert(addArgs, "--url")
		t_insert(addArgs, url)
	elseif file ~= "" then
		t_insert(addArgs, "--file")
		t_insert(addArgs, file)
	else
		pastedPath = GuideSync.RepoRoot() .. "/tools/guide_sync/.paste.txt"
		GuideSync.WriteFile(pastedPath, text)
		t_insert(addArgs, "--file")
		t_insert(addArgs, pastedPath)
	end
	if self.busy then
		return
	end
	self:SetBusy(true, "Добавление гайда...")
	GuideSync.RunBackground(addArgs, function(ok, log)
		if not ok then
			self:SetBusy(false, "Ошибка: " .. tostring(log or ""))
			self:RefreshList()
			return
		end
		if not translateNow then
			self:SetBusy(false, "Гайд поставлен в очередь")
			self.site = site
			self:RefreshList()
			return
		end
		local syncArgs = { "sync", "--id", id }
		if self:EnglishUi() then
			syncArgs = { "--no-translate", "sync", "--id", id }
		end
		if file ~= "" then
			t_insert(syncArgs, "--file")
			t_insert(syncArgs, file)
		elseif pastedPath then
			t_insert(syncArgs, "--file")
			t_insert(syncArgs, pastedPath)
		end
		GuideSync.RunBackground(syncArgs, function(syncOk, syncLog)
			self:SetBusy(false, syncOk and "Перевод завершён" or ("Ошибка: " .. tostring(syncLog or "")))
			self.site = site
			self:RefreshList()
		end)
	end)
end

function GuidesTabClass:OpenSettingsPopup()
	local cfg = GuideSync.LoadConfig()
	local controls = { }
	controls.urlLabel = new("LabelControl"):LabelControl(nil, { 0, 18, 0, 16 }, "^7base_url:")
	controls.url = new("EditControl"):EditControl(nil, { 0, 36, 420, 20 }, cfg.base_url, nil, nil, nil, nil)
	controls.modelLabel = new("LabelControl"):LabelControl(nil, { 0, 62, 0, 16 }, "^7model:")
	controls.model = new("EditControl"):EditControl(nil, { 0, 80, 420, 20 }, cfg.model, nil, nil, nil, nil)
	controls.keyLabel = new("LabelControl"):LabelControl(nil, { 0, 106, 0, 16 }, "^7api_key:")
	controls.key = new("EditControl"):EditControl(nil, { 0, 124, 420, 20 }, cfg.api_key, nil, nil, nil, nil)
	controls.status = new("LabelControl"):LabelControl(nil, { 0, 150, 0, 16 }, "")
	controls.check = new("ButtonControl"):ButtonControl(nil, { -110, 176, 150, 20 }, "Проверить Ollama", function()
		controls.status.label = "^7Проверка Ollama..."
		GuideSync.CheckOllama(function(ok, detail)
			if ok then
				controls.status.label = "^2Ollama доступна"
			else
				controls.status.label = "^1Ollama не отвечает: " .. tostring(detail or "")
			end
		end)
	end)
	controls.install = new("ButtonControl"):ButtonControl(nil, { 60, 176, 150, 20 }, "Установить Ollama", function()
		GuideSync.OpenOllamaInstall()
		controls.status.label = "^7Открыта страница загрузки Ollama"
	end)
	controls.save = new("ButtonControl"):ButtonControl(nil, { -50, 208, 80, 20 }, "Сохранить", function()
		GuideSync.SaveConfig({
			base_url = trim(controls.url.buf),
			model = trim(controls.model.buf),
			api_key = controls.key.buf or "",
		})
		main:ClosePopup()
		self.progress = "Настройки перевода сохранены"
	end)
	controls.cancel = new("ButtonControl"):ButtonControl(nil, { 50, 208, 80, 20 }, "Отмена", function()
		main:ClosePopup()
	end)
	main:OpenPopup(460, 246, "Настройки перевода", controls, "save", "url", "cancel")
end

function GuidesTabClass:Draw(viewPort, inputEvents)
	self.x = viewPort.x
	self.y = viewPort.y
	self.width = viewPort.width
	self.height = viewPort.height

	if self.busy then
		local line = trim(GuideSync.ReadProgress())
		if line ~= "" then
			self.progress = line
		end
	end

	self:ProcessControlsInput(inputEvents, viewPort)
	main:DrawBackground(viewPort)
	self:DrawControls(viewPort)
end
