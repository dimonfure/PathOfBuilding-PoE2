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
		local title = value.title or (value.meta and value.meta.title) or value.id
		local mark = value.status == "paused" and "^x7F7F7F" or "^7"
		local queued = (not value.title and (not value.meta or not value.meta.title)) and " [очередь]" or ""
		return mark .. title .. queued
	end
	self.controls.guideList.OnSelect = function(_, _, value)
		self.selected = value
		self:UpdateChangedBanner()
	end
	self.controls.guideList.OnSelKeyDown = function(_, _, key)
		if key == "F2" then
			self:OpenRenamePopup()
		end
	end

	local function panelX()
		local listW = self.controls.guideList:GetSize()
		return listW + 16
	end
	local btnW, btnH, gap = 156, 20, 6
	self.controls.open = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { panelX, 72, btnW, btnH }, "Открыть гайд", function()
		self:OpenSelected()
	end)
	self.controls.importBuild = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { function()
		return panelX() + btnW + gap
	end, 72, btnW, btnH }, "Импортировать билд", function()
		self:ImportSelectedBuild()
	end)
	self.controls.rename = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { panelX, 72 + btnH + gap, btnW, btnH }, "Переименовать", function()
		self:OpenRenamePopup()
	end)
	self.controls.pause = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { function()
		return panelX() + btnW + gap
	end, 72 + btnH + gap, btnW, btnH }, function()
		if self.selected and self.selected.status == "paused" then
			return "Продолжить"
		end
		return "Пауза"
	end, function()
		self:TogglePause()
	end)
	self.controls.delete = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { panelX, 72 + (btnH + gap) * 2, btnW, btnH }, "Удалить", function()
		self:DeleteSelected()
	end)
	self.controls.export = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { function()
		return panelX() + btnW + gap
	end, 72 + (btnH + gap) * 2, btnW, btnH }, "Экспорт", function()
		self:OpenPackPopup(true)
	end)
	self.controls.importPack = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { panelX, 72 + (btnH + gap) * 3, btnW, btnH }, "Импорт", function()
		self:OpenPackPopup(false)
	end)
	self.controls.open.enabled = function() return self.selected ~= nil end
	self.controls.importBuild.enabled = function() return self.selected ~= nil end
	self.controls.rename.enabled = function() return self.selected ~= nil end
	self.controls.pause.enabled = function() return self.selected ~= nil end
	self.controls.delete.enabled = function() return self.selected ~= nil end
	self.controls.export.enabled = function() return self.selected ~= nil end
	self.controls.importPack.enabled = function() return self.selected ~= nil end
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

local function clipToWidth(text, size, maxWidth)
	text = tostring(text or "")
	if maxWidth <= 8 or DrawStringWidth(size, "VAR", text) <= maxWidth then
		return text
	end
	local ellipsis = "..."
	local ellW = DrawStringWidth(size, "VAR", ellipsis)
	local lo, hi = 0, #text
	while lo < hi do
		local mid = math.floor((lo + hi + 1) / 2)
		if DrawStringWidth(size, "VAR", text:sub(1, mid) .. ellipsis) <= maxWidth - 0 and ellW < maxWidth then
			lo = mid
		else
			hi = mid - 1
		end
	end
	return text:sub(1, lo) .. ellipsis
end

function GuidesTabClass:DrawDetailCard()
	local listW = self.controls.guideList:GetSize()
	local x = (self.x or 0) + listW + 16
	local y = (self.y or 0) + 72 + 20 * 4 + 6 * 4 + 10
	local w = math.max(180, (self.x or 0) + self.width - x - 16)
	local h = math.max(120, (self.y or 0) + self.height - y - 48)
	SetDrawColor(0.55, 0.55, 0.55)
	DrawImage(nil, x, y, w, h)
	SetDrawColor(0.08, 0.08, 0.08)
	DrawImage(nil, x + 1, y + 1, w - 2, h - 2)

	local item = self.selected
	local pad = 10
	local textW = w - pad * 2
	if not item then
		SetDrawColor(0.6, 0.6, 0.6)
		DrawString(x + pad, y + pad, "LEFT", 14, "VAR", "Нет гайдов для этого сайта")
		return
	end
	local meta = item.meta or { }
	local title = item.title or meta.title or item.id
	SetDrawColor(1, 1, 1)
	DrawString(x + pad, y + pad, "LEFT", 18, "VAR", clipToWidth(title, 18, textW))

	local rows = {
		{ "Источник", tostring(item.source or meta.source or "") },
		{ "Статус", item.status == "paused" and "пауза" or "активен" },
		{ "Дата", tostring(meta.updated or item.updated or "нет") },
		{ "Изменения", tostring(meta.what_changed or "нет") },
	}
	local rowY = y + pad + 26
	for _, row in ipairs(rows) do
		SetDrawColor(0.75, 0.75, 0.75)
		DrawString(x + pad, rowY, "LEFT", 14, "VAR", row[1] .. ":")
		SetDrawColor(1, 1, 1)
		local labelW = 92
		local value = row[2]
		if row[1] == "Источник" then
			local wrapped = main:WrapString(value, 14, textW - labelW)
			for i, line in ipairs(wrapped) do
				if i > 3 then
					break
				end
				local shown = line
				if i == 3 and wrapped[4] then
					shown = clipToWidth(line, 14, textW - labelW)
				elseif i == #wrapped then
					shown = clipToWidth(line, 14, textW - labelW)
				end
				DrawString(x + pad + labelW, rowY, "LEFT", 14, "VAR", shown)
				rowY = rowY + 16
			end
			if #wrapped == 0 then
				rowY = rowY + 16
			else
				rowY = rowY + 4
			end
		else
			DrawString(x + pad + labelW, rowY, "LEFT", 14, "VAR", clipToWidth(value, 14, textW - labelW))
			rowY = rowY + 20
		end
	end
end

function GuidesTabClass:OpenRenamePopup()
	if not self.selected then
		return
	end
	local current = self.selected.title or (self.selected.meta and self.selected.meta.title) or self.selected.id
	local controls = { }
	controls.label = new("LabelControl"):LabelControl(nil, { 0, 20, 0, 16 }, "^7Новое название:")
	controls.name = new("EditControl"):EditControl(nil, { 0, 40, 320, 20 }, current, nil, nil, nil, nil)
	controls.ok = new("ButtonControl"):ButtonControl(nil, { -50, 74, 80, 20 }, "Сохранить", function()
		local title = trim(controls.name.buf)
		main:ClosePopup()
		if title == "" then
			self.progress = "Укажите название гайда"
			return
		end
		local ok, err = GuideSync.RenameGuide(self.selected.id, title)
		if not ok then
			self.progress = err or "Не удалось переименовать гайд"
			return
		end
		self.progress = "Название сохранено"
		self:RefreshList()
	end)
	controls.cancel = new("ButtonControl"):ButtonControl(nil, { 50, 74, 80, 20 }, "Отмена", function()
		main:ClosePopup()
	end)
	main:OpenPopup(360, 110, "Переименовать гайд", controls, "ok", "name", "cancel")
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
	controls.file = new("EditControl"):EditControl(nil, { -44, 80, 372, 20 }, "", nil, nil, nil, nil)
	controls.browse = new("ButtonControl"):ButtonControl(nil, { 196, 80, 84, 20 }, "Обзор...", function()
		local path, err = GuideSync.BrowseGuideFile()
		if path then
			controls.file:SetText(path, true)
		elseif err then
			self.progress = err
		end
	end)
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

	for i, event in ipairs(inputEvents) do
		if event and event.type == "KeyDown" and event.key == "F2" and self.selected and not main.popups[1] then
			self:OpenRenamePopup()
			inputEvents[i] = nil
			break
		end
	end

	self:ProcessControlsInput(inputEvents, viewPort)
	main:DrawBackground(viewPort)
	self:DrawControls(viewPort)
	self:DrawDetailCard()
end
