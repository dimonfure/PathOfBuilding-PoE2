-- Path of Building
--
-- Module: Utf8Fs
-- Windows file helpers for UTF-8 paths and Cyrillic build names.
-- LuaJIT io.open / os.rename / os.remove use ANSI APIs, so UTF-8 paths
-- are converted to the active code page or opened with UTF-16 Win32 calls.
--
local Utf8Fs = { }

local isWindows = package.config:sub(1, 1) == "\\"
local ffiOk, ffi = pcall(require, "ffi")
local installed = false

local function hasHighBytes(text)
	return type(text) == "string" and text:find("[\128-\255]") ~= nil
end

function Utf8Fs.IsValidUtf8(text)
	if type(text) ~= "string" then
		return false
	end
	local i, n = 1, #text
	while i <= n do
		local b = text:byte(i)
		if b < 128 then
			i = i + 1
		else
			local need, minCont, maxCont
			if b >= 0xC2 and b <= 0xDF then
				need, minCont, maxCont = 1, 0x80, 0xBF
			elseif b == 0xE0 then
				need, minCont, maxCont = 2, 0xA0, 0xBF
			elseif b >= 0xE1 and b <= 0xEC then
				need, minCont, maxCont = 2, 0x80, 0xBF
			elseif b == 0xED then
				need, minCont, maxCont = 2, 0x80, 0x9F
			elseif b >= 0xEE and b <= 0xEF then
				need, minCont, maxCont = 2, 0x80, 0xBF
			elseif b == 0xF0 then
				need, minCont, maxCont = 3, 0x90, 0xBF
			elseif b >= 0xF1 and b <= 0xF3 then
				need, minCont, maxCont = 3, 0x80, 0xBF
			elseif b == 0xF4 then
				need, minCont, maxCont = 3, 0x80, 0x8F
			else
				return false
			end
			if i + need > n then
				return false
			end
			local first = text:byte(i + 1)
			if first < minCont or first > maxCont then
				return false
			end
			for k = 2, need do
				local c = text:byte(i + k)
				if not c or c < 0x80 or c > 0xBF then
					return false
				end
			end
			i = i + need + 1
		end
	end
	return true
end

local acpReady = false
local kernel32
local function ensureAcp()
	if acpReady or not ffiOk or not isWindows then
		return acpReady
	end
	-- Path of Building-PoE2.exe is 32-bit Win32: kernel32 uses __stdcall.
	-- LuaJIT ignores __stdcall on 64-bit, so the same cdef is safe there.
	local cdefConv = pcall(ffi.cdef, [[
		unsigned int __stdcall GetACP(void);
		int __stdcall MultiByteToWideChar(unsigned int CodePage, unsigned long dwFlags, const char *lpMultiByteStr, int cbMultiByte, wchar_t *lpWideCharStr, int cchWideChar);
		int __stdcall WideCharToMultiByte(unsigned int CodePage, unsigned long dwFlags, const wchar_t *lpWideCharStr, int cchWideChar, char *lpMultiByteStr, int cbMultiByte, const char *lpDefaultChar, int *lpUsedDefaultChar);
	]])
	local cdefIo = pcall(ffi.cdef, [[
		void * __stdcall CreateFileW(const wchar_t *lpFileName, unsigned long dwDesiredAccess, unsigned long dwShareMode, void *lpSecurityAttributes, unsigned long dwCreationDisposition, unsigned long dwFlagsAndAttributes, void *hTemplateFile);
		int __stdcall ReadFile(void *hFile, void *lpBuffer, unsigned long nNumberOfBytesToRead, unsigned long *lpNumberOfBytesRead, void *lpOverlapped);
		int __stdcall WriteFile(void *hFile, const void *lpBuffer, unsigned long nNumberOfBytesToWrite, unsigned long *lpNumberOfBytesWritten, void *lpOverlapped);
		int __stdcall CloseHandle(void *hObject);
		int __stdcall DeleteFileW(const wchar_t *lpFileName);
		int __stdcall MoveFileW(const wchar_t *lpExistingFileName, const wchar_t *lpNewFileName);
		int __stdcall RemoveDirectoryW(const wchar_t *lpPathName);
	]])
	if not cdefConv or not cdefIo then
		return false
	end
	local ok, lib = pcall(ffi.load, "kernel32")
	if ok then
		kernel32 = lib
	end
	acpReady = kernel32 ~= nil or pcall(function()
		return ffi.C.MultiByteToWideChar
	end)
	return acpReady
end

local function C()
	return kernel32 or ffi.C
end

local function codePage()
	if not isWindows or not ffiOk or not ensureAcp() then
		return 65001
	end
	local ok, acp = pcall(function()
		return tonumber(C().GetACP())
	end)
	return (ok and acp) or 0
end

local function utf8ToWideImpl(text)
	if not ffiOk or type(text) ~= "string" then
		return nil
	end
	if not ensureAcp() then
		return nil
	end
	local CP_UTF8 = 65001
	local wlen = C().MultiByteToWideChar(CP_UTF8, 0, text, #text, nil, 0)
	if wlen <= 0 then
		return nil
	end
	local wide = ffi.new("wchar_t[?]", wlen + 1)
	C().MultiByteToWideChar(CP_UTF8, 0, text, #text, wide, wlen)
	wide[wlen] = 0
	return wide, wlen
end

function Utf8Fs.Utf8ToWide(text)
	local ok, wide, wlen = pcall(utf8ToWideImpl, text)
	if not ok then
		return nil
	end
	return wide, wlen
end

local function wideToUtf8Impl(wide, wlen)
	if not ffiOk or not wide then
		return nil
	end
	if not ensureAcp() then
		return nil
	end
	local CP_UTF8 = 65001
	wlen = wlen or -1
	local len = C().WideCharToMultiByte(CP_UTF8, 0, wide, wlen, nil, 0, nil, nil)
	if len <= 0 then
		return nil
	end
	local buf = ffi.new("char[?]", len + 1)
	C().WideCharToMultiByte(CP_UTF8, 0, wide, wlen, buf, len, nil, nil)
	if wlen == -1 and len > 0 then
		len = len - 1
	end
	return ffi.string(buf, len)
end

function Utf8Fs.WideToUtf8(wide, wlen)
	local ok, result = pcall(wideToUtf8Impl, wide, wlen)
	if not ok then
		return nil
	end
	return result
end

local function convertCodePageImpl(text, fromCp, toCp)
	if not ffiOk or type(text) ~= "string" or text == "" then
		return text
	end
	if not ensureAcp() then
		return nil
	end
	local wlen = C().MultiByteToWideChar(fromCp, 0, text, #text, nil, 0)
	if wlen <= 0 then
		return nil
	end
	local wide = ffi.new("wchar_t[?]", wlen + 1)
	C().MultiByteToWideChar(fromCp, 0, text, #text, wide, wlen)
	local alen = C().WideCharToMultiByte(toCp, 0, wide, wlen, nil, 0, nil, nil)
	if alen <= 0 then
		return nil
	end
	local out = ffi.new("char[?]", alen + 1)
	-- WideCharToMultiByte rejects a non-NULL lpUsedDefaultChar when CodePage is CP_UTF8.
	local used
	if toCp ~= 65001 then
		used = ffi.new("int[1]")
	end
	C().WideCharToMultiByte(toCp, 0, wide, wlen, out, alen, nil, used)
	if used and used[0] ~= 0 then
		return nil
	end
	return ffi.string(out, alen)
end

local function convertCodePage(text, fromCp, toCp)
	local ok, result = pcall(convertCodePageImpl, text, fromCp, toCp)
	if not ok then
		return nil
	end
	return result
end

local function utf8ToAnsiImpl(text)
	if not isWindows or type(text) ~= "string" or text == "" or not hasHighBytes(text) then
		return text
	end
	local acp = codePage()
	if acp == 65001 then
		return text
	end
	return convertCodePage(text, 65001, acp) or text
end

function Utf8Fs.Utf8ToAnsi(text)
	local ok, result = pcall(utf8ToAnsiImpl, text)
	if ok and type(result) == "string" then
		return result
	end
	return text
end

local function ansiToUtf8Impl(text)
	if not isWindows or type(text) ~= "string" or text == "" or not hasHighBytes(text) then
		return text
	end
	if Utf8Fs.IsValidUtf8(text) then
		return text
	end
	local acp = codePage()
	if acp == 65001 or acp == 0 then
		return text
	end
	return convertCodePage(text, acp, 65001) or text
end

function Utf8Fs.AnsiToUtf8(text)
	local ok, result = pcall(ansiToUtf8Impl, text)
	if ok and type(result) == "string" then
		return result
	end
	return text
end

function Utf8Fs.DisplayName(name)
	local ok, result = pcall(Utf8Fs.AnsiToUtf8, name)
	if ok and result ~= nil then
		return result
	end
	return name
end

local function nativePathImpl(path)
	if not isWindows or type(path) ~= "string" then
		return path
	end
	if Utf8Fs.IsValidUtf8(path) then
		return Utf8Fs.Utf8ToAnsi(path)
	end
	return path
end

function Utf8Fs.NativePath(path)
	local ok, result = pcall(nativePathImpl, path)
	if ok and result ~= nil then
		return result
	end
	return path
end

local INVALID_HANDLE = ffiOk and ffi.cast("void*", -1) or nil
local GENERIC_READ = 0x80000000
local GENERIC_WRITE = 0x40000000
local FILE_SHARE_READ = 0x00000001
local FILE_SHARE_WRITE = 0x00000002
local OPEN_EXISTING = 3
local CREATE_ALWAYS = 2
local OPEN_ALWAYS = 4
local FILE_ATTRIBUTE_NORMAL = 0x80

local function wideHandle(path, access, disposition)
	local wide = Utf8Fs.Utf8ToWide(path)
	if not wide then
		return nil
	end
	local handle = C().CreateFileW(wide, access, FILE_SHARE_READ + FILE_SHARE_WRITE, nil, disposition, FILE_ATTRIBUTE_NORMAL, nil)
	if handle == nil or handle == INVALID_HANDLE then
		return nil
	end
	return handle
end

local function readHandle(handle)
	local chunks = { }
	local buf = ffi.new("char[?]", 65536)
	local read = ffi.new("unsigned long[1]")
	while true do
		if C().ReadFile(handle, buf, 65536, read, nil) == 0 then
			break
		end
		if read[0] == 0 then
			break
		end
		chunks[#chunks + 1] = ffi.string(buf, read[0])
	end
	C().CloseHandle(handle)
	return table.concat(chunks)
end

local function writeHandle(handle, data)
	data = data or ""
	local written = ffi.new("unsigned long[1]")
	local ok = C().WriteFile(handle, data, #data, written, nil) ~= 0
	C().CloseHandle(handle)
	return ok
end

local function memoryFile(content, writer)
	local pos = 1
	local file = { }
	function file:read(...)
		local args = { ... }
		if #args == 0 or args[1] == "*l" or args[1] == "*line" then
			if pos > #content then
				return nil
			end
			local nl = content:find("\n", pos, true)
			local line
			if nl then
				line = content:sub(pos, nl - 1):gsub("\r$", "")
				pos = nl + 1
			else
				line = content:sub(pos)
				pos = #content + 1
			end
			return line
		elseif args[1] == "*a" or args[1] == "*all" then
			local rest = content:sub(pos)
			pos = #content + 1
			return rest
		elseif type(args[1]) == "number" then
			if pos > #content then
				return nil
			end
			local chunk = content:sub(pos, pos + args[1] - 1)
			pos = pos + #chunk
			return chunk
		end
		return content:sub(pos)
	end
	function file:write(data)
		if writer then
			content = content .. tostring(data or "")
			return self
		end
		return nil, "file not open for writing"
	end
	function file:close()
		if writer then
			writer(content)
			writer = nil
		end
		return true
	end
	function file:lines()
		return function()
			return self:read("*l")
		end
	end
	function file:seek()
		return 0
	end
	return file
end

local function wideOpen(path, mode)
	mode = mode or "r"
	local writing = mode:find("w", 1, true) or mode:find("a", 1, true)
	local reading = mode:find("r", 1, true) or mode:find("+", 1, true)
	if writing and not mode:find("a", 1, true) then
		return memoryFile("", function(data)
			local handle = wideHandle(path, GENERIC_WRITE, CREATE_ALWAYS)
			if handle then
				writeHandle(handle, data)
			end
		end)
	end
	local handle = wideHandle(path, GENERIC_READ + (writing and GENERIC_WRITE or 0), reading and OPEN_EXISTING or OPEN_ALWAYS)
	if not handle then
		return nil, "cannot open " .. tostring(path)
	end
	local content = readHandle(handle)
	if mode:find("a", 1, true) then
		return memoryFile(content, function(data)
			local out = wideHandle(path, GENERIC_WRITE, CREATE_ALWAYS)
			if out then
				writeHandle(out, data)
			end
		end)
	end
	if writing then
		return memoryFile(content, function(data)
			local out = wideHandle(path, GENERIC_WRITE, CREATE_ALWAYS)
			if out then
				writeHandle(out, data)
			end
		end)
	end
	return memoryFile(content)
end

local function openImpl(path, mode)
	local rawOpen = Utf8Fs._rawOpen or io.open
	local file, err = rawOpen(path, mode)
	if file then
		return file, err
	end
	if not isWindows then
		return nil, err
	end
	local native = Utf8Fs.NativePath(path)
	if native ~= path then
		file, err = rawOpen(native, mode)
		if file then
			return file, err
		end
	end
	if ffiOk and ensureAcp() and hasHighBytes(path) then
		return wideOpen(Utf8Fs.IsValidUtf8(path) and path or Utf8Fs.AnsiToUtf8(path), mode)
	end
	return nil, err
end

function Utf8Fs.Open(path, mode)
	local rawOpen = Utf8Fs._rawOpen or io.open
	local ok, file, err = pcall(openImpl, path, mode)
	if ok then
		return file, err
	end
	local implErr = file
	local fallbackOk, fallbackFile, fallbackErr = pcall(rawOpen, path, mode)
	if fallbackOk and fallbackFile then
		return fallbackFile, fallbackErr
	end
	return nil, implErr or fallbackErr or err
end

local function removeImpl(path)
	local rawRemove = Utf8Fs._rawRemove or os.remove
	local ok, err = rawRemove(path)
	if ok then
		return ok, err
	end
	if not isWindows then
		return ok, err
	end
	local native = Utf8Fs.NativePath(path)
	if native ~= path then
		ok, err = rawRemove(native)
		if ok then
			return ok, err
		end
	end
	if ffiOk and ensureAcp() then
		local wide = Utf8Fs.Utf8ToWide(Utf8Fs.IsValidUtf8(path) and path or Utf8Fs.AnsiToUtf8(path))
		if wide and C().DeleteFileW(wide) ~= 0 then
			return true
		end
		if wide and C().RemoveDirectoryW(wide) ~= 0 then
			return true
		end
	end
	return ok, err
end

function Utf8Fs.Remove(path)
	local rawRemove = Utf8Fs._rawRemove or os.remove
	local ok, result, err = pcall(removeImpl, path)
	if ok then
		return result, err
	end
	local implErr = result
	local fallbackOk, fallbackResult, fallbackErr = pcall(rawRemove, path)
	if fallbackOk and fallbackResult then
		return fallbackResult, fallbackErr
	end
	return nil, implErr or fallbackErr or err
end

local function renameImpl(src, dst)
	local rawRename = Utf8Fs._rawRename or os.rename
	local ok, err = rawRename(src, dst)
	if ok then
		return ok, err
	end
	if not isWindows then
		return ok, err
	end
	local nativeSrc, nativeDst = Utf8Fs.NativePath(src), Utf8Fs.NativePath(dst)
	if nativeSrc ~= src or nativeDst ~= dst then
		ok, err = rawRename(nativeSrc, nativeDst)
		if ok then
			return ok, err
		end
	end
	if ffiOk and ensureAcp() then
		local wideSrc = Utf8Fs.Utf8ToWide(Utf8Fs.IsValidUtf8(src) and src or Utf8Fs.AnsiToUtf8(src))
		local wideDst = Utf8Fs.Utf8ToWide(Utf8Fs.IsValidUtf8(dst) and dst or Utf8Fs.AnsiToUtf8(dst))
		if wideSrc and wideDst and C().MoveFileW(wideSrc, wideDst) ~= 0 then
			return true
		end
	end
	return ok, err
end

function Utf8Fs.Rename(src, dst)
	local rawRename = Utf8Fs._rawRename or os.rename
	local ok, result, err = pcall(renameImpl, src, dst)
	if ok then
		return result, err
	end
	local implErr = result
	local fallbackOk, fallbackResult, fallbackErr = pcall(rawRename, src, dst)
	if fallbackOk and fallbackResult then
		return fallbackResult, fallbackErr
	end
	return nil, implErr or fallbackErr or err
end

local function existsImpl(path)
	local file = Utf8Fs.Open(path, "rb")
	if file then
		file:close()
		return true
	end
	if NewFileSearch then
		local native = Utf8Fs.NativePath(path)
		if NewFileSearch(native) or NewFileSearch(path) then
			return true
		end
	end
	return false
end

function Utf8Fs.Exists(path)
	local ok, result = pcall(existsImpl, path)
	if ok then
		return result
	end
	local rawOpen = Utf8Fs._rawOpen or io.open
	local rawOk, file = pcall(rawOpen, path, "rb")
	if rawOk and file then
		pcall(function()
			file:close()
		end)
		return true
	end
	if NewFileSearch then
		local searchOk, handle = pcall(NewFileSearch, path)
		if searchOk and handle then
			return true
		end
	end
	return false
end

-- NewFileSearch returns C++ userdata; assigning methods on it fails.
-- Proxy methods through __index and translate GetFileName for the UI.
local function wrapSearchHandle(handle)
	if not handle then
		return nil
	end
	local proxy = { }
	return setmetatable(proxy, {
		__index = function(_, key)
			if key == "GetFileName" then
				return function()
					local name = handle:GetFileName()
					return Utf8Fs.DisplayName(name)
				end
			end
			local value = handle[key]
			if type(value) == "function" then
				return function(_, ...)
					return value(handle, ...)
				end
			end
			return value
		end,
	})
end

local function installImpl()
	Utf8Fs._rawOpen = io.open
	Utf8Fs._rawRemove = os.remove
	Utf8Fs._rawRename = os.rename
	if not isWindows then
		return
	end
	ensureAcp()
	Utf8Fs._rawMakeDir = MakeDir
	Utf8Fs._rawRemoveDir = RemoveDir
	Utf8Fs._rawFileSearch = NewFileSearch
	io.open = function(path, mode)
		return Utf8Fs.Open(path, mode)
	end
	os.remove = function(path)
		return Utf8Fs.Remove(path)
	end
	os.rename = function(src, dst)
		return Utf8Fs.Rename(src, dst)
	end
	if type(MakeDir) == "function" then
		local rawMakeDir = MakeDir
		MakeDir = function(path)
			local ok, err = rawMakeDir(path)
			if ok then
				return ok, err
			end
			local nativeOk, native = pcall(Utf8Fs.NativePath, path)
			if nativeOk then
				return rawMakeDir(native)
			end
			return ok, err
		end
	end
	if type(RemoveDir) == "function" then
		local rawRemoveDir = RemoveDir
		RemoveDir = function(path, recurse)
			local ok, err = rawRemoveDir(path, recurse)
			if ok then
				return ok, err
			end
			local nativeOk, native = pcall(Utf8Fs.NativePath, path)
			if nativeOk then
				return rawRemoveDir(native, recurse)
			end
			return ok, err
		end
	end
	if type(NewFileSearch) == "function" then
		local rawSearch = NewFileSearch
		NewFileSearch = function(pattern, foldersOnly)
			local handle = rawSearch(pattern, foldersOnly)
			if not handle and type(pattern) == "string" then
				local nativeOk, native = pcall(Utf8Fs.NativePath, pattern)
				if nativeOk then
					handle = rawSearch(native, foldersOnly)
				end
			end
			if not handle then
				return nil
			end
			local wrapOk, proxy = pcall(wrapSearchHandle, handle)
			if wrapOk and proxy then
				return proxy
			end
			return handle
		end
	end
end

function Utf8Fs.Install()
	if installed then
		return
	end
	installed = true
	local ok = pcall(installImpl)
	if not ok then
		if Utf8Fs._rawOpen then
			io.open = Utf8Fs._rawOpen
		end
		if Utf8Fs._rawRemove then
			os.remove = Utf8Fs._rawRemove
		end
		if Utf8Fs._rawRename then
			os.rename = Utf8Fs._rawRename
		end
		if Utf8Fs._rawMakeDir ~= nil then
			MakeDir = Utf8Fs._rawMakeDir
		end
		if Utf8Fs._rawRemoveDir ~= nil then
			RemoveDir = Utf8Fs._rawRemoveDir
		end
		if Utf8Fs._rawFileSearch ~= nil then
			NewFileSearch = Utf8Fs._rawFileSearch
		end
	end
end

return Utf8Fs
