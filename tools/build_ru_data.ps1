# Builds L10n/ru_exact.tsv and L10n/ru_stats.tsv from cached PoE2 RU/EN sources:
# 1. guides.lootkeeper.com skill-tree i18n/ru.json (node names, classes, ascendancies, # stats)
# 2. Exiled-Exchange-2 en/ru items.ndjson, stats.ndjson, client_strings.js
# 3. poe2db.tw us/ru pages (Skill_Gems, Support_Gems, Spirit_Gems, Lineage_Supports,
#    Notable, Keystone, Ascendancy_class, Unique_item, Keywords, Liquid_Emotions, Essence)

param(
	[string]$Root = "$PSScriptRoot\..\src",
	[string]$Cache = "$PSScriptRoot\cache"
)

$ErrorActionPreference = "Stop"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$exact = @{}   # English string -> Russian string
$stats = @{}   # Normalized '#'-templated English stat -> Russian '#'-templated stat

function Clean-Text([string]$s) {
	if ([string]::IsNullOrWhiteSpace($s)) { return "" }
	$s = [System.Net.WebUtility]::HtmlDecode($s)
	$s = $s -replace "`u{0301}", ""
	$s = [regex]::Replace($s, '<br\s*/?>', "`n")
	$s = [regex]::Replace($s, '<[^>]+>', '')
	# Unwrap PoE2 [Keyword|Display] or [Keyword] brackets
	$s = [regex]::Replace($s, '\[([^\]|]+)(?:\|([^\]]+))?\]', {
		param($m) if ($m.Groups[2].Success -and $m.Groups[2].Value -ne "") { $m.Groups[2].Value } else { $m.Groups[1].Value }
	})
	$s = $s -replace "`r", ""
	return $s.Trim()
}

function Clean-OneLine([string]$s) {
	$s = Clean-Text $s
	$s = [regex]::Replace($s, '\s+', ' ').Trim()
	return $s
}

# Canonical stat normalizer:
# - Replaces parenthesized ranges (10-15) or (10—15) with '#'
# - Replaces bare numbers 12 or 12.5 with '#'
# - Lowercases and collapses whitespace
function Norm-StatKey([string]$s) {
	$s = Clean-OneLine $s
	if ($s -eq "") { return "" }
	$s = [regex]::Replace($s, '\(\s*[+-]?\d+(?:\.\d+)?\s*[-–—]\s*[+-]?\d+(?:\.\d+)?\s*\)', '#')
	$s = [regex]::Replace($s, '\d+(?:\.\d+)?', '#')
	$s = [regex]::Replace($s, '\s+', ' ').Trim().ToLowerInvariant()
	return $s
}

function Norm-RuTemplate([string]$s) {
	$s = Clean-OneLine $s
	if ($s -eq "") { return "" }
	$s = [regex]::Replace($s, '\(\s*[+-]?\d+(?:\.\d+)?\s*[-–—]\s*[+-]?\d+(?:\.\d+)?\s*\)', '#')
	$s = [regex]::Replace($s, '\d+(?:\.\d+)?', '#')
	$s = [regex]::Replace($s, '\s+', ' ').Trim()
	return $s
}

function Add-Exact([string]$en, [string]$ru, [bool]$overwrite = $false) {
	$en = Clean-OneLine $en
	$ru = Clean-OneLine $ru
	if ($en -eq "" -or $ru -eq "" -or $en -eq $ru) { return }
	if ($ru -notmatch '[А-Яа-яЁё]') { return }
	if ($overwrite -or -not $exact.ContainsKey($en)) {
		$exact[$en] = $ru
	}
}

function Add-StatPair([string]$enRaw, [string]$ruRaw, [bool]$overwrite = $false) {
	# Split multi-line stat blocks if line count matches
	$enLines = ($enRaw -replace "`r","") -split "`n" | % { $_.Trim() } | ? { $_ -ne "" }
	$ruLines = ($ruRaw -replace "`r","") -split "`n" | % { $_.Trim() } | ? { $_ -ne "" }
	if ($enLines.Count -gt 1 -and $enLines.Count -eq $ruLines.Count) {
		for ($i = 0; $i -lt $enLines.Count; $i++) {
			Add-StatPair $enLines[$i] $ruLines[$i] $overwrite
		}
		return
	}
	$enKey = Norm-StatKey $enRaw
	$ruTpl = Norm-RuTemplate $ruRaw
	if ($enKey -eq "" -or $ruTpl -eq "") { return }
	if ($ruTpl -notmatch '[А-Яа-яЁё]') { return }
	$enHashes = ([regex]::Matches($enKey, '#')).Count
	$ruHashes = ([regex]::Matches($ruTpl, '#')).Count
	if ($enHashes -eq 0 -and $ruHashes -eq 0) {
		Add-Exact $enRaw $ruRaw $overwrite
	}
	if ($enHashes -ne $ruHashes) { return }
	if ($overwrite -or -not $stats.ContainsKey($enKey)) {
		$stats[$enKey] = $ruTpl
	}
	# If template starts with '# ' (from trade matchers where sign is inside '#'), also register '+# ' and '-# '
	if ($enKey.StartsWith("# ") -and $ruTpl.StartsWith("# ")) {
		if ($overwrite -or -not $stats.ContainsKey("+" + $enKey)) { $stats["+" + $enKey] = "+" + $ruTpl }
		if ($overwrite -or -not $stats.ContainsKey("-" + $enKey)) { $stats["-" + $enKey] = "-" + $ruTpl }
	}
	if ($enKey.StartsWith("#% ") -and $ruTpl.StartsWith("#% ")) {
		if ($overwrite -or -not $stats.ContainsKey("+" + $enKey)) { $stats["+" + $enKey] = "+" + $ruTpl }
		if ($overwrite -or -not $stats.ContainsKey("-" + $enKey)) { $stats["-" + $enKey] = "-" + $ruTpl }
	}
}

Write-Host "1) Loading lootkeeper_ru.json..."
$lk = [IO.File]::ReadAllText("$Cache\lootkeeper_ru.json", $utf8NoBom) | ConvertFrom-Json
foreach ($p in $lk.classes.PSObject.Properties)      { Add-Exact $p.Name $p.Value $true }
foreach ($p in $lk.ascendancies.PSObject.Properties) { Add-Exact $p.Name $p.Value $true }
foreach ($p in $lk.names.PSObject.Properties)        { Add-Exact $p.Name $p.Value $true }
foreach ($p in $lk.stats.PSObject.Properties) {
	$k = Norm-StatKey $p.Name
	$v = Norm-RuTemplate $p.Value
	if ($k -ne "" -and $v -match '[А-Яа-яЁё]') {
		$enH = ([regex]::Matches($k, '#')).Count
		$ruH = ([regex]::Matches($v, '#')).Count
		if ($enH -eq $ruH) { $stats[$k] = $v }
		if ($enH -eq 0 -and $ruH -eq 0) { Add-Exact $p.Name $p.Value $false }
	}
}
Write-Host "   exact=$($exact.Count) stats=$($stats.Count)"

Write-Host "2) Loading Exiled-Exchange-2 items & stats..."
# Items: ru file already contains refName (EN) + name (RU)
$enItemsByRef = @{}
foreach ($line in [IO.File]::ReadLines("$Cache\ee2_en_items.ndjson", $utf8NoBom)) {
	$o = $line | ConvertFrom-Json
	if ($o.refName) { $enItemsByRef[$o.refName] = $o }
}
foreach ($line in [IO.File]::ReadLines("$Cache\ee2_ru_items.ndjson", $utf8NoBom)) {
	$o = $line | ConvertFrom-Json
	if ($o.refName -and $o.name) {
		Add-Exact $o.refName $o.name $false
	}
	if ($o.augment -and $enItemsByRef.ContainsKey($o.refName)) {
		$enAug = $enItemsByRef[$o.refName].augment
		if ($enAug -and $enAug.Count -eq $o.augment.Count) {
			for ($i = 0; $i -lt $o.augment.Count; $i++) {
				if ($enAug[$i].string -and $o.augment[$i].string) {
					Add-StatPair $enAug[$i].string $o.augment[$i].string $false
				}
			}
		}
	}
}

# Stats: pair by ref + matcher index
$enStatsByRef = @{}
foreach ($line in [IO.File]::ReadLines("$Cache\ee2_en_stats.ndjson", $utf8NoBom)) {
	$o = $line | ConvertFrom-Json
	$key = if ($o.id) { "id:" + $o.id } else { "ref:" + $o.ref }
	$enStatsByRef[$key] = $o
}
foreach ($line in [IO.File]::ReadLines("$Cache\ee2_ru_stats.ndjson", $utf8NoBom)) {
	$o = $line | ConvertFrom-Json
	$key = if ($o.id) { "id:" + $o.id } else { "ref:" + $o.ref }
	if ($enStatsByRef.ContainsKey($key)) {
		$enObj = $enStatsByRef[$key]
		$cnt = [Math]::Min($enObj.matchers.Count, $o.matchers.Count)
		for ($i = 0; $i -lt $cnt; $i++) {
			Add-StatPair $enObj.matchers[$i].string $o.matchers[$i].string $false
		}
	}
}
Write-Host "   exact=$($exact.Count) stats=$($stats.Count)"

Write-Host "3) Parsing poe2db US + RU HTML pages..."
function Parse-Poe2dbAnchors([string]$html, [string]$langPrefix) {
	$map = @{}
	# Match <a ... href="/us/Slug">Text</a> or href="Slug">Text</a>
	$rx = [regex]('<a\b[^>]*\bhref="(?:/' + $langPrefix + '/)?([A-Za-z0-9_%''-]+)"[^>]*>([^<]+)</a>')
	foreach ($m in $rx.Matches($html)) {
		$slug = $m.Groups[1].Value
		$txt = Clean-OneLine $m.Groups[2].Value
		if ($txt -ne "" -and $txt.Length -lt 120 -and -not $map.ContainsKey($slug)) {
			$map[$slug] = $txt
		}
	}
	return $map
}

function Parse-Poe2dbKeywordTags([string]$usHtml, [string]$ruHtml) {
	# Pair <tr data-filters="..."> rows by gem/support href slug and align .gem_tags KeywordPopups spans!
	$rowRx = [regex]'<tr data-filters="[^"]*">([\s\S]*?)(?=<tr data-filters=|</tbody>|</table>)'
	$usTags = @{}
	foreach ($m in $rowRx.Matches($usHtml)) {
		$row = $m.Groups[1].Value
		if ($row -match 'href="/us/([A-Za-z0-9_%''-]+)"') {
			$slug = $Matches[1]
			$spans = [regex]::Matches($row, '<span class="KeywordPopups"[^>]*>([^<]+)</span>') | % { Clean-OneLine $_.Groups[1].Value }
			if ($spans.Count -gt 0) { $usTags[$slug] = $spans }
		}
	}
	foreach ($m in $rowRx.Matches($ruHtml)) {
		$row = $m.Groups[1].Value
		if ($row -match 'href="/ru/([A-Za-z0-9_%''-]+)"') {
			$slug = $Matches[1]
			if ($usTags.ContainsKey($slug)) {
				$ruSpans = [regex]::Matches($row, '<span class="KeywordPopups"[^>]*>([^<]+)</span>') | % { Clean-OneLine $_.Groups[1].Value }
				if ($ruSpans.Count -eq $usTags[$slug].Count) {
					for ($i = 0; $i -lt $ruSpans.Count; $i++) {
						Add-Exact $usTags[$slug][$i] $ruSpans[$i] $false
					}
				}
			}
		}
	}
}

function Parse-Poe2dbColCards([string]$html, [string]$langPrefix) {
	$cards = @{}
	$parts = $html -split '<div class="col">'
	for ($p = 1; $p -lt $parts.Count; $p++) {
		$chunk = $parts[$p]
		$endIdx = $chunk.IndexOf('<div class="col">')
		if ($endIdx -ge 0) { $chunk = $chunk.Substring(0, $endIdx) }
		$slugMatch = [regex]::Match($chunk, 'href="(?:/' + $langPrefix + '/)?([A-Za-z0-9_%''-]+)"')
		if (-not $slugMatch.Success) { continue }
		$slug = $slugMatch.Groups[1].Value
		# Extract mod lines (implicitMod / explicitMod / enchantMod / runeMod)
		$mods = [regex]::Matches($chunk, '<div class="(?:implicitMod|explicitMod|enchantMod|UtilityMod)"[^>]*>([\s\S]*?)</div>') | % { Clean-OneLine $_.Groups[1].Value } | ? { $_ -ne "" }
		# Extract gem prose description from flex-grow-1 body after header/tags/tier divs
		$desc = ""
		$bodyMatch = [regex]::Match($chunk, '<div class="flex-grow-1[^"]*">([\s\S]*?)</div>\s*</div>\s*</div>\s*$')
		if (-not $bodyMatch.Success) {
			$bodyMatch = [regex]::Match($chunk, '<div class="flex-grow-1[^"]*">([\s\S]*?)</div></div></div>')
		}
		if ($bodyMatch.Success) {
			$body = $bodyMatch.Groups[1].Value
			# Strip leading <div>...</div> metadata blocks (name, gem_tags/default, Tier, Requires)
			$tail = [regex]::Replace($body, '^(?:\s*<div\b[^>]*>[\s\S]*?</div>)+', '').Trim()
			if ($tail -ne "" -and $tail -notmatch '^<div') {
				$desc = Clean-OneLine $tail
			}
		}
		if ($desc -eq "") {
			$dm = [regex]::Match($chunk, '<div>(?:Tier|Ранг|Requires|Требуется):[\s\S]*?</div>([\s\S]*?)</div>')
			if ($dm.Success) { $desc = Clean-OneLine $dm.Groups[1].Value }
		}
		$flavour = ""
		$fm = [regex]::Match($chunk, '<div class="FlavourText"[^>]*>([\s\S]*?)</div>')
		if ($fm.Success) {
			$flavour = Clean-Text $fm.Groups[1].Value
		}
		if (-not $cards.ContainsKey($slug)) {
			$cards[$slug] = @{ Mods = @($mods); Desc = $desc; Flavour = $flavour }
		} else {
			if ($cards[$slug].Desc -eq "" -and $desc -ne "") { $cards[$slug].Desc = $desc }
			if ($cards[$slug].Mods.Count -eq 0 -and $mods.Count -gt 0) { $cards[$slug].Mods = @($mods) }
			if ($cards[$slug].Flavour -eq "" -and $flavour -ne "") { $cards[$slug].Flavour = $flavour }
		}
	}
	return $cards
}

foreach ($page in @("Gem","Skill_Gems","Support_Gems","Spirit_Gems","Lineage_Supports","Notable","Keystone","Ascendancy_class","Unique_item","Keywords","Liquid_Emotions","Essence","Items","Monster")) {
	$usFile = "$Cache\poe2db_us_${page}.html"
	$ruFile = "$Cache\poe2db_ru_${page}.html"
	if (-not (Test-Path $usFile) -or -not (Test-Path $ruFile)) { continue }
	$usHtml = [IO.File]::ReadAllText($usFile, $utf8NoBom)
	$ruHtml = [IO.File]::ReadAllText($ruFile, $utf8NoBom)

	$usAnchors = Parse-Poe2dbAnchors $usHtml "us"
	$ruAnchors = Parse-Poe2dbAnchors $ruHtml "ru"
	foreach ($slug in $usAnchors.Keys) {
		if ($ruAnchors.ContainsKey($slug)) {
			Add-Exact $usAnchors[$slug] $ruAnchors[$slug] $false
		}
	}

	Parse-Poe2dbKeywordTags $usHtml $ruHtml

	$usCards = Parse-Poe2dbColCards $usHtml "us"
	$ruCards = Parse-Poe2dbColCards $ruHtml "ru"
	foreach ($slug in $usCards.Keys) {
		if (-not $ruCards.ContainsKey($slug)) { continue }
		$uc = $usCards[$slug]; $rc = $ruCards[$slug]
		if ($uc.Desc -ne "" -and $rc.Desc -ne "") {
			Add-Exact $uc.Desc $rc.Desc $false
			Add-StatPair $uc.Desc $rc.Desc $false
		}
		if ($uc.Mods.Count -gt 0 -and $uc.Mods.Count -eq $rc.Mods.Count) {
			for ($i = 0; $i -lt $uc.Mods.Count; $i++) {
				Add-StatPair $uc.Mods[$i] $rc.Mods[$i] $false
			}
		}
		if ($uc.Flavour -ne "" -and $rc.Flavour -ne "") {
			$uf = $uc.Flavour -split "`n" | % { $_.Trim() } | ? { $_ -ne "" }
			$rf = $rc.Flavour -split "`n" | % { $_.Trim() } | ? { $_ -ne "" }
			if ($uf.Count -eq $rf.Count) {
				for ($i = 0; $i -lt $uf.Count; $i++) { Add-Exact $uf[$i] $rf[$i] $false }
			}
			Add-Exact $uc.Flavour $rc.Flavour $false
		}
	}
	Write-Host "   after ${page}: exact=$($exact.Count) stats=$($stats.Count)"
}

# 4) Compositional translations for remaining PoB Tree node names & Base items & Gems
Write-Host "4) Compositional pass on PoB TreeData, Gems, and Bases..."
foreach ($ver in @("0_5","1_0")) {
	$treePath = "$Root\TreeData\$ver\tree.lua"
	if (-not (Test-Path $treePath)) { continue }
	$txt = [IO.File]::ReadAllText($treePath, $utf8NoBom)
	$names = [regex]::Matches($txt, '\bname="((?:[^"\\]|\\.)+)"') | % { $_.Groups[1].Value -replace '\\"','"' } | Select -Unique
	foreach ($n in $names) {
		if ($exact.ContainsKey($n)) { continue }
		if ($n -match '^(.+) and (.+)$') {
			$a = $Matches[1].Trim(); $b = $Matches[2].Trim()
			if ($exact.ContainsKey($a) -and $exact.ContainsKey($b)) {
				$bRu = $exact[$b]
				if ($bRu.Length -gt 1) { $bRu = $bRu.Substring(0,1).ToLower() + $bRu.Substring(1) }
				Add-Exact $n ($exact[$a] + " и " + $bRu) $false
			}
		}
	}
}

# Gems with Roman numerals or "Support" suffix or PoB skill descriptions with linebreaks normalized
foreach ($skillFile in Get-ChildItem "$Root\Data\Skills\*.lua") {
	$stxt = [IO.File]::ReadAllText($skillFile.FullName, $utf8NoBom)
	foreach ($m in [regex]::Matches($stxt, '\bdescription = "((?:[^"\\]|\\.)+)"')) {
		$rawDesc = $m.Groups[1].Value -replace '\\n', ' ' -replace '\\"', '"'
		$cleanDesc = Clean-OneLine $rawDesc
		if ($exact.ContainsKey($cleanDesc) -and $rawDesc -ne $cleanDesc) {
			$exact[$rawDesc] = $exact[$cleanDesc]
		}
	}
}

# Write TSV files (sorted for determinism)
$exactLines = New-Object System.Collections.Generic.List[string]
foreach ($k in ($exact.Keys | Sort-Object)) {
	$ek = ($k -replace "`t"," " -replace "`n"," ").Trim()
	$rv = ($exact[$k] -replace "`t"," " -replace "`n"," ").Trim()
	if ($ek -ne "" -and $rv -ne "") {
		$exactLines.Add("$ek`t$rv")
	}
}
[IO.File]::WriteAllLines("$Root\L10n\ru_exact.tsv", $exactLines, $utf8NoBom)

$statLines = New-Object System.Collections.Generic.List[string]
foreach ($k in ($stats.Keys | Sort-Object)) {
	$ek = ($k -replace "`t"," " -replace "`n"," ").Trim()
	$rv = ($stats[$k] -replace "`t"," " -replace "`n"," ").Trim()
	if ($ek -ne "" -and $rv -ne "") {
		$statLines.Add("$ek`t$rv")
	}
}
[IO.File]::WriteAllLines("$Root\L10n\ru_stats.tsv", $statLines, $utf8NoBom)

Write-Host "DONE! Wrote $($exactLines.Count) exact entries and $($statLines.Count) stat templates."
