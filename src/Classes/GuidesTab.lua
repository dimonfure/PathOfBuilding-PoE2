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

local function T(text)
	if L10n and L10n.Translate then
		return L10n.Translate(text)
	end
	return text
end

local function titleFromText(text, fallback)
	for line in tostring(text or ""):gmatch("[^\r\n]+") do
		local stripped = trim(line)
		if stripped ~= "" then
			return stripped:sub(1, 120)
		end
	end
	return fallback or "Pasted guide"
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
	self.progressPercent = nil
	self.progressMessage = ""
	self.progressHoldUntil = nil
	self.lastProgressPoll = 0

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
	self.controls.refresh = new("ButtonControl"):ButtonControl({ "LEFT", self.controls.add, "RIGHT" }, { 4, 0, 120, 20 }, "Update guide", function()
		self:RunUpdate()
	end)
	self.controls.translate = new("ButtonControl"):ButtonControl({ "LEFT", self.controls.refresh, "RIGHT" }, { 4, 0, 130, 20 }, "Translate guide", function()
		self:RunTranslate()
	end)
	self.controls.settings = new("ButtonControl"):ButtonControl({ "LEFT", self.controls.translate, "RIGHT" }, { 4, 0, 190, 20 }, "Translation settings", function()
		self:OpenSettingsPopup()
	end)
	self.controls.updateCli = new("ButtonControl"):ButtonControl({ "LEFT", self.controls.settings, "RIGHT" }, { 4, 0, 130, 20 }, "Update sync", function()
		self:UpdateGuideSyncExe()
	end)

	self.controls.changed = new("LabelControl"):LabelControl({ "TOPLEFT", self, "TOPLEFT" }, { 8, 36, 0, 32 }, function()
		return self.changedText
	end)
	self.controls.changed.y = function()
		return self:ToolbarBottom() + 4
	end
	self.controls.changed.width = function()
		return self.width - 16
	end

	self.controls.guideList = new("ListControl"):ListControl({ "TOPLEFT", self, "TOPLEFT" }, { 8, 72, 0, 0 }, 18, "VERTICAL", false, self.filtered)
	self.controls.guideList.userText = true
	self.controls.guideList.y = function()
		return self:ContentTop()
	end
	self.controls.guideList.width = function()
		return math.max(280, math.floor(self.width * 0.42))
	end
	self.controls.guideList.height = function()
		return self.height - self:ContentTop() - 68 - self:ProgressReserve()
	end
	self.controls.guideList.GetRowValue = function(_, column, _, value)
		if column ~= 1 or not value then
			return ""
		end
		local title = value.title or (value.meta and value.meta.title) or value.id
		local mark = value.status == "paused" and "^x7F7F7F" or "^7"
		local queued = (not value.title and (not value.meta or not value.meta.title)) and (" [" .. T("queued") .. "]") or ""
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
	local function panelY()
		return self:ContentTop()
	end
	local btnW, btnH, gap = 156, 20, 6
	self.controls.open = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { panelX, panelY, btnW, btnH }, "Open guide", function()
		self:OpenSelected()
	end)
	self.controls.open.y = panelY
	self.controls.importBuild = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { function()
		return panelX() + btnW + gap
	end, panelY, btnW, btnH }, "Import build", function()
		self:ImportSelectedBuild()
	end)
	self.controls.importBuild.y = panelY
	self.controls.rename = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { panelX, function()
		return panelY() + btnH + gap
	end, btnW, btnH }, "Rename", function()
		self:OpenRenamePopup()
	end)
	self.controls.pause = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { function()
		return panelX() + btnW + gap
	end, function()
		return panelY() + btnH + gap
	end, btnW, btnH }, function()
		if self.selected and self.selected.status == "paused" then
			return "Resume"
		end
		return "Pause"
	end, function()
		self:TogglePause()
	end)
	self.controls.delete = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { panelX, function()
		return panelY() + (btnH + gap) * 2
	end, btnW, btnH }, "Delete", function()
		self:DeleteSelected()
	end)
	self.controls.export = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { function()
		return panelX() + btnW + gap
	end, function()
		return panelY() + (btnH + gap) * 2
	end, btnW, btnH }, "Export", function()
		self:OpenPackPopup(true)
	end)
	self.controls.importPack = new("ButtonControl"):ButtonControl({ "TOPLEFT", self, "TOPLEFT" }, { panelX, function()
		return panelY() + (btnH + gap) * 3
	end, btnW, btnH }, "Import", function()
		self:OpenPackPopup(false)
	end)
	self.controls.open.enabled = function() return self.selected ~= nil end
	self.controls.importBuild.enabled = function() return self.selected ~= nil end
	self.controls.rename.enabled = function() return self.selected ~= nil end
	self.controls.pause.enabled = function() return self.selected ~= nil end
	self.controls.delete.enabled = function() return self.selected ~= nil end
	self.controls.export.enabled = function() return self.selected ~= nil end
	self.controls.importPack.enabled = function() return self.selected ~= nil end
	self.controls.progress = new("LabelControl"):LabelControl({ "BOTTOMLEFT", self, "BOTTOMLEFT" }, { 8, -8, 0, 14 }, function()
		return self.progress ~= "" and ("^7" .. self.progress) or ""
	end)
	self.controls.progress.width = function()
		return self.width - 16
	end

	self:RefreshList()
	-- Quietly refresh guide_sync.exe after the Guides tab is created.
	GuideSync.MaybeUpdateCli(true)
	return self
end

function GuidesTabClass:ToolbarBottom()
	return (self.width or 0) < 1100 and 52 or 28
end

function GuidesTabClass:ContentTop()
	return self:ToolbarBottom() + 40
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
		self.changedText = "^xE0C070" .. T("What changed") .. "^7  " .. tostring(newest.updated or "") .. "  —  " .. tostring(newest.what_changed)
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

local function drawUserText(x, y, align, size, font, text)
	if L10n and L10n.WithoutTranslation then
		L10n.WithoutTranslation(DrawString, x, y, align, size, font, text)
	else
		DrawString(x, y, align, size, font, text)
	end
end

function GuidesTabClass:DrawDetailCard()
	local listW = self.controls.guideList:GetSize()
	local x = (self.x or 0) + listW + 16
	local y = (self.y or 0) + self:ContentTop() + 20 * 4 + 6 * 4 + 10
	local w = math.max(180, (self.x or 0) + self.width - x - 16)
	local h = math.max(120, (self.y or 0) + self.height - y - 48 - self:ProgressReserve())
	SetDrawColor(0.55, 0.55, 0.55)
	DrawImage(nil, x, y, w, h)
	SetDrawColor(0.08, 0.08, 0.08)
	DrawImage(nil, x + 1, y + 1, w - 2, h - 2)

	local item = self.selected
	local pad = 10
	local textW = w - pad * 2
	if not item then
		SetDrawColor(0.6, 0.6, 0.6)
		DrawString(x + pad, y + pad, "LEFT", 14, "VAR", "No guides for this site")
		return
	end
	local meta = item.meta or { }
	local title = item.title or meta.title or item.id
	SetDrawColor(1, 1, 1)
	drawUserText(x + pad, y + pad, "LEFT", 18, "VAR", clipToWidth(title, 18, textW))

	local rows = {
		{ T("Source"), tostring(item.source or meta.source or "") },
		{ T("Status"), item.status == "paused" and T("paused") or T("active") },
		{ T("Date"), tostring(meta.updated or item.updated or T("none")) },
		{ T("Changes"), tostring(meta.what_changed or T("none")) },
	}
	local rowY = y + pad + 26
	for _, row in ipairs(rows) do
		SetDrawColor(0.75, 0.75, 0.75)
		DrawString(x + pad, rowY, "LEFT", 14, "VAR", row[1] .. ":")
		SetDrawColor(1, 1, 1)
		local labelW = 92
		local value = row[2]
		if row[1] == T("Source") then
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
				drawUserText(x + pad + labelW, rowY, "LEFT", 14, "VAR", shown)
				rowY = rowY + 16
			end
			if #wrapped == 0 then
				rowY = rowY + 16
			else
				rowY = rowY + 4
			end
		else
			drawUserText(x + pad + labelW, rowY, "LEFT", 14, "VAR", clipToWidth(value, 14, textW - labelW))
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
	controls.label = new("LabelControl"):LabelControl(nil, { 0, 20, 0, 16 }, "^7New title:")
	controls.name = new("EditControl"):EditControl(nil, { 0, 40, 320, 20 }, current, nil, nil, nil, nil)
	controls.ok = new("ButtonControl"):ButtonControl(nil, { -50, 74, 80, 20 }, "Save", function()
		local title = trim(controls.name.buf)
		main:ClosePopup()
		if title == "" then
			self.progress = T("Enter a guide title")
			return
		end
		local ok, err = GuideSync.RenameGuide(self.selected.id, title)
		if not ok then
			self.progress = T(err or "Could not rename the guide")
			return
		end
		self.progress = T("Title saved")
		self:RefreshList()
	end)
	controls.cancel = new("ButtonControl"):ButtonControl(nil, { 50, 74, 80, 20 }, "Cancel", function()
		main:ClosePopup()
	end)
	main:OpenPopup(360, 110, "Rename guide", controls, "ok", "name", "cancel")
end

function GuidesTabClass:ProgressReserve()
	return self:ShowProgressBar() and 22 or 0
end

function GuidesTabClass:ShowProgressBar()
	if self.busy then
		return true
	end
	return self.progressHoldUntil and GetTime() < self.progressHoldUntil
end

function GuidesTabClass:UpdateProgressFromFile()
	local text = GuideSync.ReadProgress()
	local percent, message = GuideSync.ParseProgress(text)
	if percent then
		self.progressPercent = math.max(0, math.min(100, percent))
		self.progressMessage = T(GuideSync.TranslateProgress(message or ""))
		if self.progressMessage ~= "" then
			self.progress = string.format("%d%% · %s", self.progressPercent, self.progressMessage)
		else
			self.progress = string.format("%d%%", self.progressPercent)
		end
		return
	end
	local line = trim(text)
	if line ~= "" and not line:match("^%{") then
		self.progress = T(GuideSync.TranslateProgress(line))
	end
end

function GuidesTabClass:SetBusy(busy, text)
	self.busy = busy
	self.progress = text or self.progress
	if busy then
		self.progressPercent = 0
		self.progressMessage = text or ""
		self.progressHoldUntil = nil
		self.lastProgressPoll = 0
	end
	self.controls.refresh.enabled = not busy
	if self.controls.translate then
		self.controls.translate.enabled = not busy
	end
	self.controls.add.enabled = not busy
	if self.controls.updateCli then
		self.controls.updateCli.enabled = not busy
	end
end

function GuidesTabClass:FinishBusy(ok, text)
	if ok then
		self.progressPercent = 100
		self.progressMessage = text or T("Done")
		self.progressHoldUntil = GetTime() + 1600
		self.progress = string.format("100%% · %s", self.progressMessage)
	else
		self.progressHoldUntil = nil
		self.progressPercent = nil
		self.progressMessage = ""
	end
	self:SetBusy(false, ok and self.progress or text)
end

local function collectResults(log)
	local data = GuideSync.LastResult(log) or { }
	if type(data.results) == "table" then
		return data.results
	end
	return { data }
end

function GuidesTabClass:StatusAfterSync(kind, log)
	local results = collectResults(log)
	local anyChanged, anyTranslated, anySkipped, anyStale = false, false, false, false
	for _, item in ipairs(results) do
		if type(item) == "table" then
			if item.changed then
				anyChanged = true
			end
			if (tonumber(item.translated_blocks) or 0) > 0 then
				anyTranslated = true
			end
			if item.changed == false or item.skipped_translation then
				anySkipped = true
			end
			if item.translation_stale then
				anyStale = true
			end
		end
	end
	if kind == "translate" then
		if anySkipped and not anyTranslated and not anyChanged then
			return T("Translation skipped: guide text did not change")
		end
		return T("Translation finished")
	end
	if not anyChanged then
		return T("Guide is already up to date")
	end
	if anyStale then
		return T("Guide updated. Translation is out of date")
	end
	return T("Update finished")
end

function GuidesTabClass:RunCli(args, doneText, kind)
	if self.busy then
		return
	end
	self:SetBusy(true, T("Starting guide_sync..."))
	GuideSync.RunBackground(args, function(ok, log)
		local text = doneText
		if ok and kind then
			text = self:StatusAfterSync(kind, log)
		elseif ok then
			text = doneText or T("Done")
		else
			text = T("Error:") .. " " .. tostring(log or "")
		end
		self:FinishBusy(ok, text)
		self:RefreshList()
	end)
end

function GuidesTabClass:EnglishUi()
	return L10n and L10n.lang == "en"
end

function GuidesTabClass:SyncTargetArgs(base)
	local args = { }
	for _, value in ipairs(base) do
		args[#args + 1] = value
	end
	if self.selected and self.selected.id then
		args[#args + 1] = "--id"
		args[#args + 1] = self.selected.id
	end
	return args
end

function GuidesTabClass:RunUpdate()
	self:RunCli(self:SyncTargetArgs({ "--no-translate", "sync" }), nil, "update")
end

function GuidesTabClass:RunTranslate()
	self:RunCli(self:SyncTargetArgs({ "sync", "--force" }), nil, "translate")
end

function GuidesTabClass:UpdateGuideSyncExe()
	if self.busy then
		return
	end
	self:SetBusy(true, T("Checking guide_sync.exe..."))
	GuideSync.MaybeUpdateCli(false, function(ok, message)
		local text = message ~= "" and T(message) or (ok and T("Done") or T("Could not update guide_sync.exe"))
		self:FinishBusy(ok, text)
	end)
end

function GuidesTabClass:OpenSelected()
	if not self.selected then
		return
	end
	local source = self.selected.source or (self.selected.meta and self.selected.meta.source)
	if GuideSync.IsWebSource(source) then
		self:OpenLiveGuide()
		return
	end
	local name = self:EnglishUi() and "/guide_en.html" or "/guide.html"
	local path = GuideSync.GuideDir(self.selected.id) .. name
	local file = io.open(path, "rb")
	if not file then
		self.progress = T("Guide is not downloaded yet — click Update")
		return
	end
	file:close()
	local ok, err = GuideSync.OpenGuideHtml(path)
	if not ok then
		self.progress = T(err or "Could not open the guide")
	end
end

-- Opens the live site with the pre-translated overlay. guide_sync open only writes the
-- extension files and starts the browser; it never starts or calls Ollama.
function GuidesTabClass:OpenLiveGuide()
	local guide = self.selected
	local args = { "open", "--id", guide.id }
	if self:EnglishUi() then
		t_insert(args, 1, "--no-translate")
	end
	self.progress = T("Opening guide...")
	GuideSync.RunBackground(args, function(ok, log)
		if not ok then
			-- An older guide_sync.exe without "open": show the offline copy or the plain site.
			local offline = GuideSync.GuideDir(guide.id) .. (self:EnglishUi() and "/guide_en.html" or "/guide.html")
			if not GuideSync.OpenGuideHtml(offline) then
				OpenURL(guide.source or (guide.meta and guide.meta.source))
			end
			self.progress = T("Could not open the guide") .. ": " .. tostring(log or "")
			return
		end
		local result = GuideSync.LastResult(log) or { }
		if result.overlay == false then
			self.progress = T("No Edge or Chrome found: guide opened without translation")
		elseif result.has_translation == false and not self:EnglishUi() then
			self.progress = T("Guide opened. Click Translate guide to pre-translate it")
		else
			self.progress = T("Guide opened")
		end
	end, { tag = "open", progressFile = GuideSync.EnsureUserData() .. "/.open-progress.txt" })
end

local function metaText(value)
	if type(value) ~= "string" then
		return ""
	end
	return trim(value)
end

local function isPlannerUrl(url)
	local lower = (url or ""):lower()
	return lower:find("maxroll.gg/poe2/planner", 1, true) ~= nil
end

local function canImportUrl(url)
	if url == "" or isPlannerUrl(url) then
		return false
	end
	if buildSites and buildSites.websiteList then
		for _, site in ipairs(buildSites.websiteList) do
			if url:match(site.matchURL) then
				return true
			end
		end
	end
	return false
end

local function sendToImport(tab, text)
	tab.build.viewMode = "IMPORT"
	tab.build.importTab.controls.importCodeIn:SetText(text, true)
	tab.build.importTab:SelectControl(tab.build.importTab.controls.importCodeIn)
end

function GuidesTabClass:ImportSelectedBuild()
	if not self.selected then
		return
	end
	local meta = self.selected.meta or GuideSync.LoadMeta(self.selected.id)
	local code = metaText(meta.pob_code)
	if code ~= "" then
		sendToImport(self, code)
		return
	end
	local pobUrl = metaText(meta.pob_url)
	if pobUrl ~= "" then
		if canImportUrl(pobUrl) then
			sendToImport(self, pobUrl)
		else
			OpenURL(pobUrl)
		end
		return
	end
	local plannerUrl = metaText(meta.planner_url)
	if plannerUrl ~= "" then
		OpenURL(plannerUrl)
		return
	end
	self.progress = T("meta.json has no build link or code")
end

function GuidesTabClass:TogglePause()
	if not self.selected then
		return
	end
	local paused = self.selected.status ~= "paused"
	local ok, err = GuideSync.SetGuidePaused(self.selected.id, paused)
	if not ok then
		self.progress = T(err or "Could not update status")
		return
	end
	self.progress = T("Status updated")
	self:RefreshList()
end

function GuidesTabClass:DeleteSelected()
	if not self.selected then
		return
	end
	local id = self.selected.id
	local name = self.selected.title or (self.selected.meta and self.selected.meta.title) or id
	main:OpenConfirmPopup("Delete guide", T("Delete guide") .. " " .. name .. "?", "Delete", function()
		local ok, err = GuideSync.RemoveGuide(id)
		if ok then
			self.selected = nil
			self.progress = T("Guide deleted")
		else
			if err and err:find("[\128-\255]") then
				self.progress = err
			else
				self.progress = T(err or "Could not delete the guide")
			end
		end
		self:RefreshList()
	end)
end

function GuidesTabClass:OpenPackPopup(isExport)
	if not self.selected then
		return
	end
	local controls = { }
	controls.label = new("LabelControl"):LabelControl(nil, { 0, 20, 0, 16 }, isExport and "^7Export file path (.json or .zip):" or "^7Import file path (.json or .zip):")
	controls.path = new("EditControl"):EditControl(nil, { 0, 42, 420, 20 }, GuideSync.UserDataDir() .. "/" .. self.selected.id .. ".json", nil, nil, nil, nil)
	controls.ok = new("ButtonControl"):ButtonControl(nil, { -70, 74, 80, 20 }, isExport and "Export" or "Import", function()
		local path = trim(controls.path.buf)
		main:ClosePopup()
		if path == "" then
			return
		end
		if isExport then
			self:RunCli({ "export", "--id", self.selected.id, "--out", path }, T("Export finished"))
		else
			self:RunCli({ "import", "--id", self.selected.id, "--src", path }, T("Import finished"))
		end
	end)
	controls.cancel = new("ButtonControl"):ButtonControl(nil, { 70, 74, 80, 20 }, "Cancel", function()
		main:ClosePopup()
	end)
	main:OpenPopup(460, 110, isExport and "Export translation" or "Import translation", controls, "ok", "path", "cancel")
end

function GuidesTabClass:OpenAddPopup()
	local controls = { }
	controls.urlLabel = new("LabelControl"):LabelControl(nil, { 0, 18, 0, 16 }, "^7Guide URL:")
	controls.url = new("EditControl"):EditControl(nil, { 0, 36, 460, 20 }, "", nil, nil, nil, nil)
	controls.fileLabel = new("LabelControl"):LabelControl(nil, { 0, 62, 0, 16 }, "^7Local .html / .mhtml file:")
	controls.file = new("EditControl"):EditControl(nil, { -44, 80, 372, 20 }, "", nil, nil, nil, nil)
	controls.browse = new("ButtonControl"):ButtonControl(nil, { 196, 80, 84, 20 }, "Browse...", function()
		local path, err = GuideSync.BrowseGuideFile()
		if path then
			controls.file:SetText(path, true)
		elseif err then
			self.progress = T(err)
		end
	end)
	controls.textLabel = new("LabelControl"):LabelControl(nil, { 0, 106, 0, 16 }, "^7Or paste text:")
	controls.text = new("EditControl"):EditControl(nil, { 0, 124, 460, 80 }, "", nil, "^%C\t\n", nil, nil, nil, true)
	controls.now = new("ButtonControl"):ButtonControl(nil, { -90, 220, 140, 20 }, "Translate now", function()
		self:SubmitAdd(controls, true)
	end)
	controls.queue = new("ButtonControl"):ButtonControl(nil, { 70, 220, 120, 20 }, "Add to queue", function()
		self:SubmitAdd(controls, false)
	end)
	controls.cancel = new("ButtonControl"):ButtonControl(nil, { 200, 220, 80, 20 }, "Cancel", function()
		main:ClosePopup()
	end)
	main:OpenPopup(500, 260, "Add guide", controls, "now", "url", "cancel")
end

function GuidesTabClass:SubmitAdd(controls, translateNow)
	local url = trim(controls.url.buf)
	local file = trim(controls.file.buf)
	local text = trim(controls.text.buf)
	main:ClosePopup()
	if url == "" and file == "" and text == "" then
		self.progress = T("Enter a URL, file, or text")
		return
	end
	local source = url ~= "" and url or (file ~= "" and file or "pasted-text")
	local site = url ~= "" and GuideSync.DetectSite(url) or self.site
	local id = GuideSync.MakeId(source)
	local addArgs = { "add", "--id", id, "--site", site }
	local pastedPath
	local pastedTitle
	if url ~= "" then
		t_insert(addArgs, "--url")
		t_insert(addArgs, url)
	elseif file ~= "" then
		t_insert(addArgs, "--file")
		t_insert(addArgs, file)
	else
		pastedPath = GuideSync.PastePath(id)
		pastedTitle = titleFromText(text, id)
		GuideSync.WriteFile(pastedPath, text)
		t_insert(addArgs, "--file")
		t_insert(addArgs, pastedPath)
		t_insert(addArgs, "--title")
		t_insert(addArgs, pastedTitle)
	end
	if self.busy then
		return
	end
	self:SetBusy(true, T("Adding guide..."))
	GuideSync.RunBackground(addArgs, function(ok, log)
		if not ok then
			self:FinishBusy(false, T("Error:") .. " " .. tostring(log or ""))
			self:RefreshList()
			return
		end
		if not translateNow then
			self:FinishBusy(true, T("Guide added to the queue"))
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
			self:FinishBusy(syncOk, syncOk and T("Translation finished") or (T("Error:") .. " " .. tostring(syncLog or "")))
			self.site = site
			self:RefreshList()
		end)
	end)
end

function GuidesTabClass:RefreshOllamaModels(controls)
	if not controls or not controls.modelDrop then
		return
	end
	self.ollamaFetchId = (self.ollamaFetchId or 0) + 1
	local fetchId = self.ollamaFetchId
	controls.status.label = "^7Loading Ollama models..."
	GuideSync.FetchOllamaModels(trim(controls.url.buf), function(ok, detail)
		if fetchId ~= self.ollamaFetchId or not main.popups[1] then
			return
		end
		if not ok then
			controls.modelDrop:SetList({ trim(controls.model.buf) ~= "" and trim(controls.model.buf) or "No models" })
			controls.status.label = "^1Ollama is not responding: " .. tostring(detail or "")
			return
		end
		local names = detail or { }
		if #names == 0 then
			controls.modelDrop:SetList({ "No models" })
			controls.status.label = "^7Ollama returned no models"
			return
		end
		controls.modelDrop:SetList(names)
		local current = trim(controls.model.buf)
		for i, name in ipairs(names) do
			if name == current then
				controls.modelDrop:SetSel(i, true)
				break
			end
		end
		controls.status.label = "^2Ollama models loaded"
	end)
end

function GuidesTabClass:OpenSettingsPopup()
	local cfg = GuideSync.LoadConfig()
	local controls = { }
	controls.urlLabel = new("LabelControl"):LabelControl(nil, { 0, 18, 0, 16 }, "^7base_url:")
	controls.url = new("EditControl"):EditControl(nil, { 0, 36, 420, 20 }, cfg.base_url, nil, nil, nil, nil)
	controls.modelLabel = new("LabelControl"):LabelControl(nil, { 0, 62, 0, 16 }, "^7model:")
	controls.model = new("EditControl"):EditControl(nil, { 0, 80, 420, 20 }, cfg.model, nil, nil, nil, nil)
	controls.modelDrop = new("DropDownControl"):DropDownControl(nil, { -44, 106, 328, 20 }, { cfg.model }, function(_, value)
		if type(value) == "string" and value ~= "" and value ~= "No models" then
			controls.model:SetText(value, true)
		end
	end)
	controls.modelRefresh = new("ButtonControl"):ButtonControl(nil, { 196, 106, 84, 20 }, "Update", function()
		self:RefreshOllamaModels(controls)
	end)
	controls.keyLabel = new("LabelControl"):LabelControl(nil, { 0, 132, 0, 16 }, "^7api_key:")
	controls.key = new("EditControl"):EditControl(nil, { 0, 150, 420, 20 }, cfg.api_key, nil, nil, nil, nil)
	controls.status = new("LabelControl"):LabelControl(nil, { 0, 176, 0, 16 }, "")
	controls.check = new("ButtonControl"):ButtonControl(nil, { -110, 202, 150, 20 }, "Test Ollama", function()
		controls.status.label = "^7Checking Ollama..."
		GuideSync.CheckOllama(function(ok, detail)
			if ok then
				controls.status.label = "^2Ollama is available"
			else
				controls.status.label = "^1Ollama is not responding: " .. tostring(detail or "")
			end
		end, trim(controls.url.buf))
	end)
	controls.install = new("ButtonControl"):ButtonControl(nil, { 60, 202, 150, 20 }, "Install Ollama", function()
		GuideSync.OpenOllamaInstall()
		controls.status.label = "^7Opened the Ollama download page"
	end)
	controls.save = new("ButtonControl"):ButtonControl(nil, { -50, 234, 80, 20 }, "Save", function()
		GuideSync.SaveConfig({
			base_url = trim(controls.url.buf),
			model = trim(controls.model.buf),
			api_key = controls.key.buf or "",
		})
		self.ollamaFetchId = (self.ollamaFetchId or 0) + 1
		main:ClosePopup()
		self.progress = T("Translation settings saved")
	end)
	controls.cancel = new("ButtonControl"):ButtonControl(nil, { 50, 234, 80, 20 }, "Cancel", function()
		self.ollamaFetchId = (self.ollamaFetchId or 0) + 1
		main:ClosePopup()
	end)
	main:OpenPopup(460, 272, "Translation settings", controls, "save", "url", "cancel")
	self:RefreshOllamaModels(controls)
end

function GuidesTabClass:DrawProgressBar()
	if not self:ShowProgressBar() then
		self.progressHoldUntil = nil
		return
	end
	local x = (self.x or 0) + 8
	local y = (self.y or 0) + self.height - 30
	local w = math.max(40, self.width - 16)
	local h = 12
	local pct = math.max(0, math.min(100, self.progressPercent or 0))
	SetDrawColor(0.28, 0.28, 0.28)
	DrawImage(nil, x, y, w, h)
	SetDrawColor(0.10, 0.10, 0.10)
	DrawImage(nil, x + 1, y + 1, w - 2, h - 2)
	if pct > 0 then
		SetDrawColor(0.32, 0.72, 0.42)
		DrawImage(nil, x + 1, y + 1, math.max(1, math.floor((w - 2) * pct / 100)), h - 2)
	end
end

function GuidesTabClass:LayoutToolbar()
	-- Extra Translate button needs a second toolbar row on typical window widths.
	if (self.width or 0) < 1100 then
		self.controls.refresh:SetAnchor("TOPLEFT", self, "TOPLEFT")
		self.controls.refresh.x = 8
		self.controls.refresh.y = 32
		self.controls.translate:SetAnchor("LEFT", self.controls.refresh, "RIGHT")
		self.controls.translate.x = 4
		self.controls.translate.y = 0
	else
		self.controls.refresh:SetAnchor("LEFT", self.controls.add, "RIGHT")
		self.controls.refresh.x = 4
		self.controls.refresh.y = 0
		self.controls.translate:SetAnchor("LEFT", self.controls.refresh, "RIGHT")
		self.controls.translate.x = 4
		self.controls.translate.y = 0
	end
	self.controls.settings:SetAnchor("LEFT", self.controls.translate, "RIGHT")
	self.controls.settings.x = 4
	self.controls.settings.y = 0
	self.controls.updateCli:SetAnchor("LEFT", self.controls.settings, "RIGHT")
	self.controls.updateCli.x = 4
	self.controls.updateCli.y = 0
end

function GuidesTabClass:Draw(viewPort, inputEvents)
	self.x = viewPort.x
	self.y = viewPort.y
	self.width = viewPort.width
	self.height = viewPort.height
	self:LayoutToolbar()

	if self.busy then
		local now = GetTime()
		if now - (self.lastProgressPoll or 0) >= 250 then
			self.lastProgressPoll = now
			self:UpdateProgressFromFile()
		end
	elseif self.progressHoldUntil and GetTime() >= self.progressHoldUntil then
		self.progressHoldUntil = nil
		self.progressPercent = nil
		if self.progressMessage ~= "" then
			self.progress = self.progressMessage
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
	self:DrawProgressBar()
end
