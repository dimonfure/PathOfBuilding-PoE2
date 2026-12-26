#@
-- Path of Building
--
-- Module: Update Check
-- Checks for updates
--
local connectionProtocol, proxyURL, noSSL = ...

local xml = require("xml")
local sha1 = require("sha1")
local curl = require("lcurl.safe")
local lzip = require("lzip")

local globalRetryLimit = 10
local function downloadFileText(source, file)
	for i = 1, 5 do
		if i > 1 then
			ConPrintf("Retrying... (%d of 5)", i)
		end
		local text = ""
		local easy = curl.easy()
		local escapedUrl = source..easy:escape(file)
		easy:setopt_url(escapedUrl)
		easy:setopt(curl.OPT_ACCEPT_ENCODING, "")
		easy:setopt(curl.OPT_FOLLOWLOCATION, 1)
		easy:setopt(curl.OPT_USERAGENT, "RuPathOfBuilding-PoE2")
		if connectionProtocol then
			easy:setopt(curl.OPT_IPRESOLVE, connectionProtocol)
		end
		if proxyURL then
			easy:setopt(curl.OPT_PROXY, proxyURL)
		end
		if noSSL then
			easy:setopt(curl.OPT_SSL_VERIFYPEER, 0)
			easy:setopt(curl.OPT_SSL_VERIFYHOST, 0)
			ConPrintf("SSL verification disabled")
		end
		easy:setopt_writefunction(function(data)
			text = text..data 
			return true
		end)
		local _, error = easy:perform()
		easy:close()
		if not error then
			return text
		end
		ConPrintf("Download failed (%s)", error:msg())
		if globalRetryLimit == 0 or i == 5 then
			return nil, error:msg()
		end
		globalRetryLimit = globalRetryLimit - 1
	end
end
local function downloadFile(source, file, outName)
	for i = 1, 5 do
		if i > 1 then
			ConPrintf("Retrying... (%d of 5)", i)
		end
		local easy = curl.easy()
		local escapedUrl = source..easy:escape(file)
		easy:setopt_url(escapedUrl)
		easy:setopt(curl.OPT_ACCEPT_ENCODING, "")
		easy:setopt(curl.OPT_FOLLOWLOCATION, 1)
		easy:setopt(curl.OPT_USERAGENT, "RuPathOfBuilding-PoE2")
		if connectionProtocol then
			easy:setopt(curl.OPT_IPRESOLVE, connectionProtocol)
		end
		if proxyURL then
			easy:setopt(curl.OPT_PROXY, proxyURL)
		end
		if noSSL then
			easy:setopt(curl.OPT_SSL_VERIFYPEER, 0)
			easy:setopt(curl.OPT_SSL_VERIFYHOST, 0)
			ConPrintf("SSL verification disabled")
		end
		local file = io.open(outName, "wb+")
		easy:setopt_writefunction(file)
		local _, error = easy:perform()
		easy:close()
		file:close()
		if not error then
			return true
		end
		ConPrintf("Download failed (%s)", error:msg())
		if globalRetryLimit == 0 or i == 5 then
			return nil, error:msg()
		end
		globalRetryLimit = globalRetryLimit - 1
	end
	return true
end

ConPrintf("Checking for update...")

-- Use built-in helpers to obtain absolute paths without spawning a shell.
local scriptPath, scriptFallback = GetScriptPath()
scriptPath = scriptPath or scriptFallback or "."
local runtimePath, runtimeFallback = GetRuntimePath()
runtimePath = runtimePath or runtimeFallback or scriptPath

-- Russian fork updates always come from dimonfure/RuPathOfBuilding-PoE2 on ru-mod.
-- Missing branch/source used to abort with "Invalid local manifest".
local FORK_BRANCH = "ru-mod"
local FORK_PLATFORM = "win32"
local FORK_HOST = "dimonfure/RuPathOfBuilding-PoE2"
local function forkSourceUrl(part)
	if part == "runtime" then
		return "https://raw.githubusercontent.com/" .. FORK_HOST .. "/{branch}/runtime/"
	elseif part == "program" or part == "tree" then
		return "https://raw.githubusercontent.com/" .. FORK_HOST .. "/{branch}/src/"
	end
	return "https://raw.githubusercontent.com/" .. FORK_HOST .. "/{branch}/"
end
local function isForkUrl(url)
	return type(url) == "string" and url:find(FORK_HOST, 1, true) ~= nil
end
local function parentDir(path)
	path = (path or ""):gsub("\\", "/")
	return path:match("^(.*)/[^/]+$") or "."
end

-- Load and process local manifest
local localVer
local localPlatform, localBranch
local localManPath
local localFiles = { }
local function loadLocalManifest()
	local candidates = {
		scriptPath.."/manifest.xml",
		scriptPath.."/../manifest.xml",
		"manifest.xml",
		"../manifest.xml",
	}
	local workDir = GetWorkDir and GetWorkDir()
	if workDir then
		workDir = workDir:gsub("\\", "/")
		candidates[#candidates + 1] = workDir.."/manifest.xml"
		candidates[#candidates + 1] = workDir.."/../manifest.xml"
	end
	for _, path in ipairs(candidates) do
		local xmlData = xml.LoadXMLFile(path)
		if xmlData then
			localManPath = path:gsub("\\", "/")
			return xmlData
		end
	end
end
local localManXML = loadLocalManifest()
-- Root files from the manifest (changelog, help, license) live next to manifest.xml, not in src/.
local installRoot = localManPath and parentDir(localManPath) or (scriptPath .. "/..")
local localSource
local runtimeExecutable
if localManXML and localManXML[1].elem == "PoBVersion" then
	for _, node in ipairs(localManXML[1]) do
		if type(node) == "table" then
			if node.elem == "Version" then
				localVer = node.attrib.number
				localPlatform = node.attrib.platform
				localBranch = node.attrib.branch
			elseif node.elem == "Source" then
				if node.attrib.part == "default" then
					localSource = node.attrib.url
				end
			elseif node.elem == "File" then
				local fullPath
				node.attrib.name = node.attrib.name:gsub("{space}", " ")
				if node.attrib.part == "runtime" then
					fullPath = runtimePath .. "/" .. node.attrib.name
				elseif node.attrib.part == "default" then
					fullPath = installRoot .. "/" .. node.attrib.name
				else
					fullPath = scriptPath .. "/" .. node.attrib.name
				end
				localFiles[node.attrib.name] = { sha1 = node.attrib.sha1, part = node.attrib.part, platform = node.attrib.platform, fullPath = fullPath }
				if node.attrib.part == "runtime" and node.attrib.name:match("Path of Building") then
					runtimeExecutable = fullPath
				end
			end
		end
	end
end
-- Recover a usable fork manifest instead of aborting when branch or source was stripped.
localBranch = FORK_BRANCH
localPlatform = localPlatform or FORK_PLATFORM
localSource = forkSourceUrl("default")
if not localVer or not next(localFiles) then
	ConPrintf("Update check failed: invalid local manifest")
	return nil, "Локальный манифест повреждён или неполный."
end
localSource = localSource:gsub("{branch}", localBranch)

-- Download and process remote manifest
local remoteVer
local remoteFiles = { }
local remoteSources = { }
local remoteManText, errMsg = downloadFileText(localSource, "manifest.xml")
if not remoteManText then
	ConPrintf("Update check failed: couldn't download version manifest")
	return nil, "Не удалось скачать манифест версии.\nПричина: "..tostring(errMsg or "неизвестная ошибка").."\nПроверьте подключение к интернету.\nЕсли вы используете прокси, укажите его в Настройках."
end
local remoteManXML = xml.ParseXML(remoteManText)
local remoteIsFork = false
if remoteManXML and remoteManXML[1].elem == "PoBVersion" then
	for _, node in ipairs(remoteManXML[1]) do
		if type(node) == "table" then
			if node.elem == "Version" then
				remoteVer = node.attrib.number
			elseif node.elem == "Source" then
				if isForkUrl(node.attrib.url) then
					remoteIsFork = true
				end
				if not remoteSources[node.attrib.part] then
					remoteSources[node.attrib.part] = { }
				end
				-- Keep downloads on the fork even if a remote file still lists upstream URLs.
				remoteSources[node.attrib.part][node.attrib.platform or "any"] = forkSourceUrl(node.attrib.part)
			elseif node.elem == "File" then
				if not node.attrib.platform or node.attrib.platform == localPlatform then
					local fullPath
					if node.attrib.part == "runtime" then
						fullPath = runtimePath .. "/" .. node.attrib.name
					elseif node.attrib.part == "default" then
						fullPath = installRoot .. "/" .. node.attrib.name
					else
						fullPath = scriptPath .. "/" .. node.attrib.name
					end
					remoteFiles[node.attrib.name] = { sha1 = node.attrib.sha1, part = node.attrib.part, platform = node.attrib.platform, fullPath = fullPath }
				end
			end
		end
	end
end
if not remoteVer or not next(remoteSources) or not next(remoteFiles) or not remoteIsFork then
	ConPrintf("Update check failed: invalid remote manifest")
	return nil, "Удалённый манифест повреждён или неполный."
end

-- Build lists of files to be updated or deleted
local updateFiles = { }
for name, data in pairs(remoteFiles) do
	data.name = name
	local sanitizedName = name:gsub("{space}", " ")
	if (not localFiles[name] or localFiles[name].sha1 ~= data.sha1) and (not localFiles[sanitizedName] or localFiles[sanitizedName].sha1 ~= data.sha1) then
		table.insert(updateFiles, data)
	elseif localFiles[name] then
		local file = io.open(localFiles[name].fullPath, "rb")
		if not file then
			ConPrintf("Warning: '%s' doesn't exist, it will be re-downloaded", data.name)
			table.insert(updateFiles, data)
		else
			local content = file:read("*a")
			file:close()
			if data.sha1 ~= sha1(content) and data.sha1 ~= sha1(content:gsub("\n", "\r\n")) then
				ConPrintf("Warning: Integrity check on '%s' failed, it will be replaced", data.name)
				table.insert(updateFiles, data)
			end
		end
	end
end
local deleteFiles = { }
for name, data in pairs(localFiles) do
	data.name = name
	local unSanitizedName = name:gsub(" ", "{space}")
	if not remoteFiles[name] and not remoteFiles[unSanitizedName] then
		table.insert(deleteFiles, data)
	end
end
	
if #updateFiles == 0 and #deleteFiles == 0 then
	ConPrintf("No update available.")
	return "none"
end

MakeDir("Update")
MakeDir(scriptPath.."/Update")
ConPrintf("Downloading update...")

-- Download changelog next to the install manifest so About/Update popups can find it.
-- Write through a temp file so a failed download cannot wipe the installed notes.
-- Also refresh src/changelog.txt: older clients open that leftover copy first.
local function copyFile(fromPath, toPath)
	local src = io.open(fromPath, "rb")
	if not src then
		return false
	end
	local data = src:read("*a")
	src:close()
	local dst = io.open(toPath, "wb")
	if not dst then
		return false
	end
	dst:write(data)
	dst:close()
	return true
end
local changelogTmp = installRoot.."/changelog.txt.tmp"
if downloadFile(localSource, "changelog.txt", changelogTmp) then
	copyFile(changelogTmp, installRoot.."/changelog.txt")
	copyFile(changelogTmp, scriptPath.."/changelog.txt")
	os.remove(changelogTmp)
else
	os.remove(changelogTmp)
	ConPrintf("Warning: couldn't download changelog.txt")
end

-- Download files that need updating
local failedFile = false
local zipFiles = { }
for index, data in ipairs(updateFiles) do
	if UpdateProgress then
		UpdateProgress("Downloading %d/%d", index, #updateFiles)
	end
	local partSources = remoteSources[data.part]
	local source = partSources[localPlatform] or partSources["any"]
	source = source:gsub("{branch}", localBranch)
	local fileName = scriptPath.."/Update/"..data.name:gsub("[\\/]","{slash}")
	data.updateFileName = fileName
	local zipName = source:match("/([^/]+%.zip)$")
	if zipName then
		if not zipFiles[zipName] then
			ConPrintf("Downloading %s...", zipName)
			local zipFileName = scriptPath.."/Update/"..zipName
			downloadFile(source, "", zipFileName)
			zipFiles[zipName] = lzip.open(zipFileName)
		end
		local zip = zipFiles[zipName]
		if zip then
			local zippedFile = zip:OpenFile(data.name)
			if zippedFile then
				local file = io.open(fileName, "wb+")
				file:write(zippedFile:Read("*a"))
				file:close()
				zippedFile:Close()
			else
				ConPrintf("Couldn't extract '%s' from '%s' (extract failed)", data.name, zipName)
			end
		else
			ConPrintf("Couldn't extract '%s' from '%s' (zip open failed)", data.name, zipName)
		end
	else
		local skipDownload
		local file = io.open(fileName, "rb")
		if file then
			local content = file:read("*all")
			if data.sha1 == sha1(content) or data.sha1 == sha1(content:gsub("\n", "\r\n")) then
				ConPrintf("Using file from previous update attempt '%s'", fileName)
				skipDownload = true
			end
			file:close()
		end
		if not skipDownload then
			ConPrintf("Downloading %s... (%d of %d)", data.name, index, #updateFiles)
			downloadFile(source, data.name, fileName)
		end
	end
	local file = io.open(fileName, "rb")
	if not file then
		failedFile = true
	else
		local content = file:read("*all")
		if data.sha1 ~= sha1(content) and data.sha1 ~= sha1(content:gsub("\n", "\r\n")) then
			ConPrintf("Hash mismatch on '%s'", fileName)
			failedFile = true
		end
		file:close()
	end
end
for name, zip in pairs(zipFiles) do
	zip:Close()
	os.remove(scriptPath.."/Update/"..name)
end
if failedFile then
	ConPrintf("Update failed: one or more files couldn't be downloaded")
	return nil, "Не удалось скачать один или несколько файлов.\nПроверьте подключение к интернету\nили повторите попытку позже."
end

-- Create new manifest. Branch, platform and Source URLs stay on the Russian fork.
localManXML = { elem = "PoBVersion" }
table.insert(localManXML, { elem = "Version", attrib = { number = remoteVer, platform = FORK_PLATFORM, branch = FORK_BRANCH } })
table.insert(localManXML, { elem = "Source", attrib = { part = "default", url = forkSourceUrl("default") } })
table.insert(localManXML, { elem = "Source", attrib = { part = "runtime", platform = FORK_PLATFORM, url = forkSourceUrl("runtime") } })
table.insert(localManXML, { elem = "Source", attrib = { part = "program", url = forkSourceUrl("program") } })
table.insert(localManXML, { elem = "Source", attrib = { part = "tree", url = forkSourceUrl("tree") } })
for name, data in pairs(remoteFiles) do
	table.insert(localManXML, { elem = "File", attrib = { name = data.name, sha1 = data.sha1, part = data.part, platform = data.platform } })
end 
xml.SaveXMLFile(localManXML, scriptPath.."/Update/manifest.xml")

-- Build list of operations to apply the update
local updateMode = "normal"
local ops = { }
local opsRuntime = { }
for _, data in pairs(updateFiles) do
	-- Ensure that the destination path of this file exists
	local dirStr = data.fullPath:sub(1,1) == "/" and "/" or ""
	for dir in data.fullPath:gmatch("([^/]+/)") do
		dirStr = dirStr .. dir
		MakeDir(dirStr)
	end
	if data.part == "runtime" then
		-- Core runtime file, will need to update from the basic environment
		-- These files will be updated on the second pass of the update script, with the first pass being run within the normal environment
		updateMode = "basic"
		table.insert(opsRuntime, 'move "'..data.updateFileName..'" "'..data.fullPath..'"')
	else
		table.insert(ops, 'move "'..data.updateFileName..'" "'..data.fullPath..'"')
	end
end
for _, data in pairs(deleteFiles) do
	table.insert(ops, 'delete "'..data.fullPath..'"')
end
-- Write the new manifest back to the file that was actually loaded (repo/install root).
local manifestDest = localManPath or (installRoot .. "/manifest.xml")
table.insert(ops, 'move "'..scriptPath..'/Update/manifest.xml" "'..manifestDest..'"')
if updateMode == "basic" then
	-- Update script will need to relaunch the normal environment after updating
	table.insert(opsRuntime, 'start "'..runtimeExecutable..'"')
	local opRuntimeFile = io.open(scriptPath.."/Update/opFileRuntime.txt", "w+")
	opRuntimeFile:write(table.concat(opsRuntime, "\n"))
	opRuntimeFile:close()
end

-- Write operations file
local opFile = io.open(scriptPath.."/Update/opFile.txt", "w+")
opFile:write(table.concat(ops, "\n"))
opFile:close()

ConPrintf("Update is ready.")
return updateMode
