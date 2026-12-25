-- Path of Building
--
-- Module: L10n
-- Interface & game-data localisation. Translates UI strings, passive tree nodes,
-- skills/gems, items, and # stat templates at draw/tooltip time without mutating
-- internal English strings parsed by PoB's calculation engine.
-- Renders non-ASCII glyphs from crisp TrueType-hinted multi-size atlases (L10n/glyphs.lua).
--
local pairs = pairs
local ipairs = ipairs
local type = type
local tonumber = tonumber
local tostring = tostring
local s_byte = string.byte
local s_sub = string.sub
local s_find = string.find
local s_lower = string.lower
local m_floor = math.floor
local m_max = math.max
local m_min = math.min
local m_abs = math.abs
local t_insert = table.insert
local t_concat = table.concat

local okUtf8, utf8Lib = pcall(require, "lua-utf8")
if okUtf8 and type(utf8Lib) == "table" then
	_G.utf8 = _G.utf8 or utf8Lib
end

local nativeDrawString = DrawString
local nativeDrawStringWidth = DrawStringWidth
local nativeDrawStringCursorIndex = DrawStringCursorIndex

L10n = {
	lang = "ru",
	suspend = 0,
	languages = {
		{ id = "ru", label = "RU", name = "Русский" },
		{ id = "en", label = "EN", name = "English" },
	},
}

local function hasHighBytes(text)
	return s_find(text, "[\128-\255]") ~= nil
end

function L10n.Lower(str)
	if type(str) ~= "string" or str == "" then
		return str
	end
	if okUtf8 and utf8Lib and hasHighBytes(str) then
		return utf8Lib.lower(str)
	end
	return s_lower(str)
end

local function loadTsvInto(path, target, allowOverwrite)
	local f = io.open(path, "r")
	if not f then
		return 0
	end
	local count = 0
	for line in f:lines() do
		local tab = s_find(line, "\t", 1, true)
		if tab and tab > 1 then
			local k = s_sub(line, 1, tab - 1)
			local v = s_sub(line, tab + 1)
			if v ~= "" and (allowOverwrite or target[k] == nil) then
				target[k] = v
				count = count + 1
			end
		end
	end
	f:close()
	return count
end

local dictionaries = { }
local function loadDictionary(lang)
	if dictionaries[lang] == nil then
		local ok, dict = pcall(LoadModule, "L10n/"..lang)
		if ok and type(dict) == "table" then
			dict.exact = dict.exact or { }
			dict.stats = dict.stats or { }
			dict.patterns = dict.patterns or { }
			-- Hand-written entries in L10n/<lang>.lua take priority over bulk TSV entries
			loadTsvInto("L10n/"..lang.."_exact.tsv", dict.exact, false)
			loadTsvInto("L10n/"..lang.."_stats.tsv", dict.stats, false)
			dictionaries[lang] = dict
		else
			dictionaries[lang] = false
			if not ok then
				ConPrintf("L10n: failed to load dictionary '%s': %s", lang, tostring(dict))
			end
		end
	end
	return dictionaries[lang]
end

local cache = { }
local cacheCount = 0

function L10n:SetLanguage(lang)
	if lang ~= "en" and not loadDictionary(lang) then
		lang = "en"
	end
	self.lang = lang
	cache = { }
	cacheCount = 0
end

function L10n:IsActive()
	return self.lang ~= "en" and self.suspend == 0
end

-- Path of Building 2 reports modifiers as CTRL, ALT and SHIFT.
local hotkeyNames = {
	CTRL = "CTRL",
	CONTROL = "CTRL",
	ALT = "ALT",
	SHIFT = "SHIFT",
}

function L10n.HotkeyHeld()
	local combo = ((main and main.showEnglishHotkey) or "CTRL+ALT"):upper()
	local needed = { }
	for key in combo:gmatch("[^+%s]+") do
		local name = hotkeyNames[key]
		if name then
			needed[name] = true
		end
	end
	if not (needed.CTRL or needed.ALT or needed.SHIFT) then
		return false
	end
	for name in pairs(needed) do
		if not IsKeyDown(name) then
			return false
		end
	end
	return true
end

function L10n.ShouldShowEnglish()
	return L10n.lang ~= "en" and L10n.HotkeyHeld()
end

-- Runs func with translation disabled, used for controls that display user-entered text
function L10n.WithoutTranslation(func, ...)
	L10n.suspend = L10n.suspend + 1
	local results = { pcall(func, ...) }
	L10n.suspend = L10n.suspend - 1
	if not results[1] then
		error(results[2], 0)
	end
	return unpack(results, 2, #results)
end

function L10n.Ui(text)
	if type(text) ~= "string" then
		return text
	end
	return L10n.Translate(text)
end

-- =========
-- Translate
-- =========

-- Unwraps PoE2 [Keyword|Display] brackets and replaces parenthesized ranges or numbers with '#'
local function normalizeStatAndCapture(str)
	if s_find(str, "[", 1, true) then
		str = str:gsub("%[([^%]|]+)|([^%]]+)%]", "%2"):gsub("%[([^%]]+)%]", "%1")
	end
	local tokens = { }
	local out = { }
	local pos = 1
	local len = #str
	while pos <= len do
		local b = s_byte(str, pos)
		if b == 40 then -- '(' check for roll range like (10-15) or (-5-10)
			local s, e = s_find(str, "^%(%s*[%+%-]?%d+%.?%d*%s*%-+%s*[%+%-]?%d+%.?%d*%s*%)", pos)
			if s then
				t_insert(tokens, s_sub(str, s, e))
				t_insert(out, "#")
				pos = e + 1
			else
				t_insert(out, "(")
				pos = pos + 1
			end
		elseif b >= 48 and b <= 57 then -- digit
			local s, e = s_find(str, "^%d+%.?%d*", pos)
			t_insert(tokens, s_sub(str, s, e))
			t_insert(out, "#")
			pos = e + 1
		else
			local nextInteresting = s_find(str, "[%(%d]", pos + 1)
			if nextInteresting then
				t_insert(out, s_sub(str, pos, nextInteresting - 1))
				pos = nextInteresting
			else
				t_insert(out, s_sub(str, pos))
				break
			end
		end
	end
	local key = s_lower(t_concat(out):gsub("%s+", " "):match("^%s*(.-)%s*$"))
	return key, tokens
end

local function applyStatTemplate(tpl, tokens)
	if #tokens == 0 then
		return tpl
	end
	local idx = 0
	return (tpl:gsub("#", function()
		idx = idx + 1
		return tokens[idx] or "#"
	end))
end

local modSuffixMap = {
	["(implicit)"] = "(собств.)",
	["(enchant)"] = "(зачар.)",
	["(rune)"] = "(руна)",
	["(crafted)"] = "(ремесл.)",
	["(fractured)"] = "(раскол.)",
	["(desecrated)"] = "(очерн.)",
	["(corrupted)"] = "(оскверн.)",
	["(mutated)"] = "(мутир.)",
	["(unmet)"] = "(не выполнено)",
}

local function translateStat(dict, str)
	local key, tokens = normalizeStatAndCapture(str)
	local tpl = dict.stats[key]
	if tpl then
		return applyStatTemplate(tpl, tokens)
	end
	-- Handle leading '+' if dictionary stored unsigned '# ...'
	if s_byte(key, 1) == 43 then -- '+'
		tpl = dict.stats[s_sub(key, 2)]
		if tpl then
			return "+" .. applyStatTemplate(tpl, tokens)
		end
	end
	return nil
end

local function translateBaseName(dict, name)
	local exact = dict.exact[name]
	if exact then
		return exact
	end
	local base, suffix = name:match("^(.-)( %(.+%))$")
	if base and dict.exact[base] then
		return dict.exact[base] .. suffix
	end
	return nil
end

local function translateCommaList(dict, core)
	if not s_find(core, ", ", 1, true) then
		return nil
	end
	-- Case 1: "Item Title, Base Type" (equipped/listed rare & unique items)
	local first, second = core:match("^([^,]+), ([^,]+)$")
	if first and second then
		local baseRu = translateBaseName(dict, second)
		if baseRu then
			local firstRu = dict.exact[first] or first
			return firstRu .. ", " .. baseRu
		end
	end
	-- Case 2: Comma-separated tags or weapon types ("AoE, Cold, Duration, Nova")
	local parts = { }
	local pos = 1
	while true do
		local comma = s_find(core, ", ", pos, true)
		local item = comma and s_sub(core, pos, comma - 1) or s_sub(core, pos)
		local tr = dict.exact[item]
		if not tr then
			return nil
		end
		t_insert(parts, tr)
		if not comma then
			break
		end
		pos = comma + 2
	end
	return #parts > 1 and t_concat(parts, ", ") or nil
end

local function translateCore(dict, core)
	-- Fast skip for numbers, punctuation, or already-Russian strings without ASCII letters
	if not s_find(core, "[A-Za-z]") then
		return nil
	end
	local exact = dict.exact[core]
	if exact then
		return exact
	end
	-- Tiered vs un-tiered gem names ("Meat Shield" <-> "Meat Shield I", "Accelerated Growth III" <-> "Accelerated Growth")
	local withTier1 = dict.exact[core .. " I"]
	if withTier1 then
		return (withTier1:gsub("%s+I$", ""))
	end
	local gemBase, roman = core:match("^(.-)%s+(I+)$")
	if not gemBase then
		gemBase, roman = core:match("^(.-)%s+(IV)$")
	end
	if not gemBase then
		gemBase, roman = core:match("^(.-)%s+(V)$")
	end
	if gemBase then
		local baseExact = dict.exact[gemBase] or (dict.exact[gemBase .. " I"] and dict.exact[gemBase .. " I"]:gsub("%s+I$", ""))
		if baseExact then
			return baseExact .. " " .. roman
		end
	end
	-- Check trailing punctuation ':', '?', '.'
	local base, punct = core:match("^(.-)%s*([:%?%.])$")
	if base and base ~= "" then
		exact = dict.exact[base]
		if exact then
			return exact .. punct
		end
	end
	-- Check leading slot/bonded prefix like "Bonded: +20 to Armour" or "Martial Weapons: ..."
	local pfxKey, pfxRest = core:match("^([%u][%a ]+: )(.+)$")
	if pfxKey then
		local pfxRu = ({
			["Bonded: "] = "Связь: ",
			["Desecrated: "] = "Осквернено: ",
			["Mutated: "] = "Мутация: ",
			["Weapon: "] = "Оружие: ",
			["Weapons: "] = "Оружие: ",
			["Martial Weapon: "] = "Боевое оружие: ",
			["Martial Weapons: "] = "Боевое оружие: ",
			["Caster: "] = "Чародейское оружие: ",
			["Wand or Staff: "] = "Жезл или посох: ",
			["Wands and Staves: "] = "Жезлы и посохи: ",
			["Bow: "] = "Лук: ",
			["Bows: "] = "Луки: ",
			["Crossbow: "] = "Самострел: ",
			["Crossbows: "] = "Самострелы: ",
			["Mace: "] = "Булава: ",
			["Maces: "] = "Булавы: ",
			["Quarterstaff: "] = "Боевой посох: ",
			["Quarterstaves: "] = "Боевые посохи: ",
			["Spear: "] = "Копьё: ",
			["Spears: "] = "Копья: ",
			["Talisman: "] = "Талисман: ",
			["Talismans: "] = "Талисманы: ",
			["Sceptre: "] = "Скипетр: ",
			["Sceptres: "] = "Скипетры: ",
			["Quiver: "] = "Колчан: ",
			["Quivers: "] = "Колчаны: ",
			["Shield: "] = "Щит: ",
			["Shields: "] = "Щиты: ",
			["Focus: "] = "Фокус: ",
			["Foci: "] = "Фокусы: ",
			["Armour: "] = "Доспехи: ",
			["Body Armour: "] = "Нательный доспех: ",
			["Helmet: "] = "Шлем: ",
			["Gloves: "] = "Перчатки: ",
			["Boots: "] = "Обувь: ",
			["Belt: "] = "Пояс: ",
			["Ring: "] = "Кольцо: ",
			["Rings: "] = "Кольца: ",
			["Amulet: "] = "Амулет: ",
			["Jewellery: "] = "Бижутерия: ",
		})[pfxKey]
		if pfxRu then
			local trRest = translateCore(dict, pfxRest)
			if trRest then
				return pfxRu .. trRest
			end
		end
	end
	-- Check trailing mod tag like " (implicit)" or " (enchant)"
	local bodyBeforeTag, modTag = core:match("^(.-)%s+(%([%l ]+%))$")
	if bodyBeforeTag and modSuffixMap[modTag] then
		local trBody = dict.exact[bodyBeforeTag] or translateStat(dict, bodyBeforeTag)
		if trBody then
			return trBody .. " " .. modSuffixMap[modTag]
		end
	end
	-- Check O(1) normalized '#' stat template
	local statOut = translateStat(dict, core)
	if statOut then
		return statOut
	end
	if base and base ~= "" and punct == "." then
		statOut = translateStat(dict, base)
		if statOut then
			return statOut .. "."
		end
	end
	-- Resource warnings end with a comma-separated skill list; translate the sentence
	-- before the item-name comma heuristic treats the last skill as a base type.
	if s_find(core, "^You do not have enough ") or s_find(core, "^You do not meet the ") then
		for _, rule in ipairs(dict.patterns) do
			if s_find(core, rule[1]) then
				return (core:gsub(rule[1], rule[2], 1))
			end
		end
	end
	-- Check comma-separated item names / gem tags / weapon requirements
	local commaOut = translateCommaList(dict, core)
	if commaOut then
		return commaOut
	end
	-- Check base name with parenthetical variant "Dualstring Bow (Maraketh)"
	local baseVarOut = translateBaseName(dict, core)
	if baseVarOut then
		return baseVarOut
	end
	-- Magic item names: "<Prefix> <BaseName> of <Suffix>" / "<BaseName> of <Suffix>" / "<Prefix> <BaseName>"
	-- Skip sentence-like strings so "All of these effects..." is not half-translated.
	local looksLikeSentence = #core > 42 or s_find(core, "[%.%?%!]") or s_find(core, " can ") or s_find(core, " the ")
	if not looksLikeSentence then
		local beforeOf, ofSuffix = core:match("^(.-)( of [A-Za-z].+)$")
		local magicCandidate = beforeOf or core
		if beforeOf and dict.exact[magicCandidate] then
			return dict.exact[magicCandidate] .. ofSuffix
		end
		local mPrefix, mRest = magicCandidate:match("^(%u[%a'-]+ )(%u.+)$")
		if mPrefix and dict.exact[mRest] then
			return dict.exact[mRest] .. " (" .. mPrefix:sub(1, -2) .. (ofSuffix or "") .. ")"
		end
	end
	-- Check Lua pattern rules
	for _, rule in ipairs(dict.patterns) do
		if s_find(core, rule[1]) then
			local out = core:gsub(rule[1], rule[2], 1)
			return out
		end
	end
	return nil
end

local function translateSegment(dict, seg)
	local lead, core, trail = seg:match("^(%s*)(.-)(%s*)$")
	if core == "" then
		return seg
	end
	local out = translateCore(dict, core)
	if out then
		return lead .. out .. trail
	end
	return seg
end

local function stripColorCodes(line)
	return (line:gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", ""))
end

local function translateLine(dict, line)
	if line == "" or not s_find(line, "[A-Za-z]") then
		return line
	end
	local exact = dict.exact[line]
	if exact then
		return exact
	end
	if not s_find(line, "^", 1, true) then
		return translateSegment(dict, line)
	end
	-- Check if stripping leading color code matches an exact or stat line cleanly
	local leadColor, rest = line:match("^(%^x%x%x%x%x%x%x)(.+)$")
	if not leadColor then
		leadColor, rest = line:match("^(%^%d)(.+)$")
	end
	if leadColor then
		-- Prefer a colour-preserving exact translation of the remainder, including inner colour codes
		local restExact = dict.exact[rest]
		if restExact then
			return leadColor .. restExact
		end
		local restBase, restPunct = rest:match("^(.-)([:%?%.])$")
		if restBase and restBase ~= "" then
			restExact = dict.exact[restBase]
			if restExact then
				return leadColor .. restExact .. restPunct
			end
		end
		if not s_find(rest, "^", 1, true) then
			return leadColor .. translateSegment(dict, rest)
		end
	end

	-- Whole-line patterns, including colour codes and variable numbers in tooltips
	for _, rule in ipairs(dict.patterns) do
		if s_find(line, rule[1]) then
			return (line:gsub(rule[1], rule[2], 1))
		end
	end

	-- Keyword colours inside the line (Burning, Life, etc.) must be kept.
	-- Calc rows only wrap the label as "^7Label^7:", which is not a keyword colour.
	local colorProbe = line:gsub("^%^x%x%x%x%x%x%x", ""):gsub("^%^%d", ""):gsub("%^x%x%x%x%x%x%x:?$", ""):gsub("%^%d:?$", "")
	local hasKeywordColors = s_find(colorProbe, "^", 1, true) ~= nil

	-- Multi-color line: also check if the stripped whole sentence is in stats/exact
	-- (e.g. ConfigTab questions with colored keywords like "Is the enemy ^xFF5500Burning^7?")
	-- Skip this shortcut when keyword colours are present so the translation can keep them.
	if not hasKeywordColors then
		local stripped = stripColorCodes(line)
		local leadWs, strippedCore, trailWs = stripped:match("^(%s*)(.-)(%s*)$")
		if strippedCore ~= "" then
			local wholeExact = dict.exact[strippedCore] or translateStat(dict, strippedCore)
			if wholeExact then
				local firstEsc = line:match("^(%^x%x%x%x%x%x%x)") or line:match("^(%^%d)") or ""
				return firstEsc .. leadWs .. wholeExact .. trailWs
			end
			local qBase, qPunct = strippedCore:match("^(.-)%s*([:%?])$")
			if qBase and qBase ~= "" then
				wholeExact = dict.exact[qBase] or translateStat(dict, qBase)
				if wholeExact then
					local firstEsc = line:match("^(%^x%x%x%x%x%x%x)") or line:match("^(%^%d)") or ""
					return firstEsc .. leadWs .. wholeExact .. qPunct .. trailWs
				end
			end
		end
	end

	local out = { }
	local pos = 1
	local len = #line
	local segStart = 1
	local translatedAny, missedAny = false, false
	local function addSegment(seg)
		local translated = translateSegment(dict, seg)
		if translated ~= seg then
			translatedAny = true
		elseif s_find(seg, "%a%a") then
			missedAny = true
		end
		t_insert(out, translated)
	end
	while pos <= len do
		local escLen
		if s_byte(line, pos) == 94 then -- '^'
			local nextByte = s_byte(line, pos + 1)
			if nextByte and nextByte >= 48 and nextByte <= 57 then
				escLen = 2
			elseif nextByte == 120 and s_find(line, "^%x%x%x%x%x%x", pos + 2) then
				escLen = 8
			end
		end
		if escLen then
			if pos > segStart then
				addSegment(s_sub(line, segStart, pos - 1))
			end
			t_insert(out, s_sub(line, pos, pos + escLen - 1))
			pos = pos + escLen
			segStart = pos
		else
			pos = pos + 1
		end
	end
	if segStart <= len then
		addSegment(s_sub(line, segStart))
	end
	if translatedAny and missedAny and s_find(line, "%?%s*$") then
		return line
	end
	return t_concat(out)
end

local function translateUncached(dict, text)
	if not s_find(text, "\n", 1, true) then
		return translateLine(dict, text)
	end
	-- Try whole multi-line block first (e.g. multi-line skill descriptions)
	local flat = text:gsub("%s+", " "):match("^%s*(.-)%s*$")
	if flat ~= "" and dict.exact[flat] then
		return dict.exact[flat]
	end
	local out = { }
	for line in (text.."\n"):gmatch("([^\n]*)\n") do
		t_insert(out, translateLine(dict, line))
	end
	return t_concat(out, "\n")
end

function L10n.Translate(text)
	if type(text) ~= "string" or L10n.lang == "en" or text == "" then
		return text
	end
	if not s_find(text, "[A-Za-z]") then
		return text
	end
	local cached = cache[text]
	if cached then
		return cached
	end
	local dict = loadDictionary(L10n.lang)
	if not dict then
		return text
	end
	local out = translateUncached(dict, text)
	if cacheCount > 60000 then
		cache = { }
		cacheCount = 0
	end
	cache[text] = out
	cacheCount = cacheCount + 1
	return out
end

function L10n.TranslateAlways(text)
	return L10n.Translate(text)
end

local function maybeTranslate(text)
	if L10n.suspend == 0 and L10n.lang ~= "en" then
		return L10n.Translate(text)
	end
	return text
end

-- =====================================
-- Crisp Multi-Size Pixel Glyph Renderer
-- =====================================

local glyphData = LoadModule("L10n/glyphs")
local availHeights = glyphData.heights or { 16 }
local fontCache = { }

local latinFallback = {
	[0x00E0] = "a", [0x00E1] = "a", [0x00E2] = "a", [0x00E4] = "a",
	[0x00E8] = "e", [0x00E9] = "e", [0x00EA] = "e", [0x00EB] = "e",
	[0x00EC] = "i", [0x00ED] = "i", [0x00EE] = "i", [0x00EF] = "i",
	[0x00F2] = "o", [0x00F3] = "o", [0x00F4] = "o", [0x00F6] = "o",
	[0x00F9] = "u", [0x00FA] = "u", [0x00FB] = "u", [0x00FC] = "u",
	[0x00C9] = "E", [0x00D6] = "O", [0x00DC] = "U",
}

local function getFont(fontName)
	local font = fontCache[fontName]
	if font == nil then
		local spec = glyphData.fonts[fontName] or glyphData.fonts["VAR"]
		font = { pad = spec.pad, w = spec.w, h = spec.h, rawSizes = spec.sizes, sizeCache = { } }
		font.handle = NewImageHandle()
		font.handle:Load(spec.file, "NEAREST", "CLAMP")
		fontCache[fontName] = font
	end
	return font
end

local function getSizeGlyphs(fontData, targetPhysH)
	local bestH = availHeights[1]
	local bestDiff = m_abs(targetPhysH - bestH)
	for i = 2, #availHeights do
		local h = availHeights[i]
		local d = m_abs(targetPhysH - h)
		if d < bestDiff then
			bestH = h
			bestDiff = d
		end
	end
	local glyphs = fontData.sizeCache[bestH]
	if not glyphs then
		glyphs = { }
		local raw = fontData.rawSizes[bestH]
		local invW = 1 / fontData.w
		local invH = 1 / fontData.h
		for cp, g in pairs(raw) do
			glyphs[cp] = {
				s1 = g[1] * invW, t1 = g[2] * invH,
				s2 = (g[1] + g[3]) * invW, t2 = (g[2] + bestH) * invH,
				w = g[3], adv = g[4],
			}
		end
		fontData.sizeCache[bestH] = glyphs
	end
	return glyphs, bestH
end

local function decodeUTF8(str, i)
	local c = s_byte(str, i)
	if c < 0x80 then
		return c, i + 1
	elseif c >= 0xC0 and c < 0xE0 then
		local c2 = s_byte(str, i + 1)
		if c2 and c2 >= 0x80 and c2 < 0xC0 then
			return (c - 0xC0) * 64 + (c2 - 0x80), i + 2
		end
	elseif c >= 0xE0 and c < 0xF0 then
		local c2, c3 = s_byte(str, i + 1, i + 2)
		if c3 and c2 >= 0x80 and c2 < 0xC0 and c3 >= 0x80 and c3 < 0xC0 then
			return (c - 0xE0) * 4096 + (c2 - 0x80) * 64 + (c3 - 0x80), i + 3
		end
	elseif c >= 0xF0 and c < 0xF8 then
		local c2, c3, c4 = s_byte(str, i + 1, i + 3)
		if c4 and c2 >= 0x80 and c2 < 0xC0 and c3 >= 0x80 and c3 < 0xC0 and c4 >= 0x80 and c4 < 0xC0 then
			return (c - 0xF0) * 262144 + (c2 - 0x80) * 4096 + (c3 - 0x80) * 64 + (c4 - 0x80), i + 4
		end
	end
	return nil, i + 1
end

local function colorEscapeLength(str, i)
	local nextByte = s_byte(str, i + 1)
	if nextByte and nextByte >= 48 and nextByte <= 57 then
		return 2
	elseif nextByte == 120 and s_find(str, "^%x%x%x%x%x%x", i + 2) then
		return 8
	end
	return nil
end

local knownGlyphs = nil
local function isAtlasGlyph(cp)
	if not knownGlyphs then
		knownGlyphs = { }
		local sample = glyphData.fonts["VAR"].sizes[availHeights[1]]
		for k in pairs(sample) do
			knownGlyphs[k] = true
		end
	end
	return knownGlyphs[cp]
end

local tokenCache = { }
local tokenCacheCount = 0
local function tokenizeLine(line)
	local tokens = tokenCache[line]
	if tokens then
		return tokens
	end
	tokens = { }
	local runBuf = { }
	local pos, len = 1, #line
	local function flushRun()
		if #runBuf > 0 then
			t_insert(tokens, { kind = "native", text = t_concat(runBuf) })
			runBuf = { }
		end
	end
	while pos <= len do
		local b = s_byte(line, pos)
		if b == 94 then
			local escLen = colorEscapeLength(line, pos)
			if escLen then
				flushRun()
				t_insert(tokens, { kind = "color", text = s_sub(line, pos, pos + escLen - 1) })
				pos = pos + escLen
			else
				t_insert(runBuf, "^")
				pos = pos + 1
			end
		elseif b >= 0x80 then
			local cp, nextPos = decodeUTF8(line, pos)
			if cp and isAtlasGlyph(cp) then
				flushRun()
				t_insert(tokens, { kind = "glyph", cp = cp })
			elseif cp and latinFallback[cp] then
				t_insert(runBuf, latinFallback[cp])
			end
			pos = nextPos
		else
			local nextSpecial = s_find(line, "[%^\128-\255]", pos + 1)
			if nextSpecial then
				t_insert(runBuf, s_sub(line, pos, nextSpecial - 1))
				pos = nextSpecial
			else
				t_insert(runBuf, s_sub(line, pos))
				break
			end
		end
	end
	flushRun()
	if tokenCacheCount > 30000 then
		tokenCache = { }
		tokenCacheCount = 0
	end
	tokenCache[line] = tokens
	tokenCacheCount = tokenCacheCount + 1
	return tokens
end

local function getRenderMetrics(height, fontName)
	local screenScale = GetScreenScale and GetScreenScale() or 1.0
	if screenScale <= 0 then screenScale = 1.0 end
	local physH = m_max(8, m_floor(height * screenScale + 0.5))
	local fontData = getFont(fontName or "VAR")
	local glyphs, bestH = getSizeGlyphs(fontData, physH)
	local texelToVirt = (physH / bestH) / screenScale
	return fontData, glyphs, bestH, texelToVirt, screenScale
end

local function lineWidth(height, font, line)
	local _, glyphs, _, texelToVirt = getRenderMetrics(height, font)
	local width = 0
	for _, token in ipairs(tokenizeLine(line)) do
		if token.kind == "native" then
			width = width + nativeDrawStringWidth(height, font, token.text)
		elseif token.kind == "glyph" then
			local g = glyphs[token.cp]
			if g then
				width = width + g.adv * texelToVirt
			end
		end
	end
	return m_floor(width + 0.5)
end

local function drawLine(x, y, height, font, line)
	local fontData, glyphs, bestH, texelToVirt, screenScale = getRenderMetrics(height, font)
	local invScreen = 1 / screenScale
	local py = m_floor(y * screenScale + 0.5) * invScreen
	local padVirt = fontData.pad * texelToVirt
	local drawH = bestH * texelToVirt
	for _, token in ipairs(tokenizeLine(line)) do
		if token.kind == "native" then
			local px = m_floor(x * screenScale + 0.5) * invScreen
			nativeDrawString(px, py, "LEFT", height, font, token.text)
			x = x + nativeDrawStringWidth(height, font, token.text)
		elseif token.kind == "color" then
			SetDrawColor(token.text)
		else
			local g = glyphs[token.cp]
			if g then
				local px = m_floor(x * screenScale + 0.5) * invScreen
				DrawImage(fontData.handle, px - padVirt, py, g.w * texelToVirt, drawH, g.s1, g.t1, g.s2, g.t2)
				x = x + g.adv * texelToVirt
			end
		end
	end
end

local function splitLines(text)
	if not s_find(text, "\n", 1, true) then
		return { text }
	end
	local lines = { }
	for line in (text.."\n"):gmatch("([^\n]*)\n") do
		t_insert(lines, line)
	end
	return lines
end

function DrawString(left, top, align, height, font, text)
	if type(text) ~= "string" then
		return nativeDrawString(left, top, align, height, font, text)
	end
	text = maybeTranslate(text)
	if not hasHighBytes(text) then
		return nativeDrawString(left, top, align, height, font, text)
	end
	local screenW = GetVirtualScreenSize()
	for index, line in ipairs(splitLines(text)) do
		local y = top + (index - 1) * height
		if line ~= "" then
			local x = left
			if align and align ~= "LEFT" then
				local width = lineWidth(height, font, line)
				if align == "CENTER" then
					x = m_floor((screenW - width) / 2 + left)
				elseif align == "RIGHT" then
					x = m_floor(screenW - width - left)
				elseif align == "CENTER_X" then
					x = m_floor(left - width / 2)
				elseif align == "RIGHT_X" then
					x = m_floor(left - width)
				end
			end
			drawLine(x, y, height, font, line)
		end
	end
end

function DrawStringWidth(height, font, text)
	if type(text) ~= "string" then
		return nativeDrawStringWidth(height, font, text)
	end
	text = maybeTranslate(text)
	if not hasHighBytes(text) then
		return nativeDrawStringWidth(height, font, text)
	end
	local width = 0
	for _, line in ipairs(splitLines(text)) do
		width = m_max(width, lineWidth(height, font, line))
	end
	return width
end

function DrawStringCursorIndex(height, font, text, cursorX, cursorY)
	if type(text) ~= "string" or not hasHighBytes(text) then
		return nativeDrawStringCursorIndex(height, font, text, cursorX, cursorY)
	end
	local lines = splitLines(text)
	local lineIdx = m_max(1, m_min(#lines, m_floor((cursorY or 0) / m_max(1, height)) + 1))
	local byteOffset = 0
	for i = 1, lineIdx - 1 do
		byteOffset = byteOffset + #lines[i] + 1
	end
	local line = lines[lineIdx]
	if cursorX <= 0 or line == "" then
		return byteOffset + 1
	end
	local _, glyphs, _, texelToVirt = getRenderMetrics(height, font)
	local x = 0
	local pos, len = 1, #line
	while pos <= len do
		local b = s_byte(line, pos)
		local nextPos, adv
		if b == 94 then
			local escLen = colorEscapeLength(line, pos)
			if escLen then
				nextPos = pos + escLen
				adv = 0
			else
				nextPos = pos + 1
				adv = nativeDrawStringWidth(height, font, "^")
			end
		elseif b >= 0x80 then
			local cp
			cp, nextPos = decodeUTF8(line, pos)
			local g = cp and glyphs[cp]
			adv = g and (g.adv * texelToVirt) or 0
		else
			nextPos = pos + 1
			adv = nativeDrawStringWidth(height, font, s_sub(line, pos, pos))
		end
		if cursorX < x + adv * 0.5 then
			return byteOffset + pos
		end
		x = x + adv
		pos = nextPos
	end
	return byteOffset + len + 1
end

return L10n
