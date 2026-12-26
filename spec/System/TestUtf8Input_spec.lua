-- Tests for UTF-8 / Cyrillic text entry, item names and path helpers.
-- A regression here would drop Russian custom item names and make saved builds
-- unreadable. Item parse and sanitiseText also affect unique import and search.
-- TestItemParse and TestCommon never assert high-byte preservation, so they
-- cannot catch this.
describe("UTF-8 and Cyrillic input", function()
	it("keeps Cyrillic letters in sanitiseText and item names", function()
		local raw = "Rarity: Rare\nПосох ёлка\nWrapped Quarterstaff\n--------\n+10 to maximum Life"
		assert.are.equals(raw, sanitiseText(raw))
		assert.are.equals("Биилд «Тест»", sanitiseText("Биилд «Тест»"))
		assert.is_not.equals("????", sanitiseText("Тест"))
		assert.are.equals("bad?", sanitiseText("bad\255"))

		local item = new("Item"):Item(raw)
		assert.is_truthy(item.raw:find("Посох ёлка", 1, true))
		assert.is_truthy(item.name:find("Посох ёлка", 1, true))
		assert.are.equals("Wrapped Quarterstaff", item.baseName)
	end)

	it("accepts Cyrillic in EditControl and deletes a whole character", function()
		local edit = new("EditControl"):EditControl(nil, { 0, 0, 200, 20 }, "", nil, "%c", 100)
		edit.shown = true
		edit.enabled = true
		edit.hasFocus = true
		edit:OnChar("П")
		edit:OnChar("р")
		edit:OnChar("и")
		edit:OnChar("в")
		edit:OnChar("е")
		edit:OnChar("т")
		assert.are.equals("Привет", edit.buf)
		edit:OnKeyDown("BACK")
		assert.are.equals("Приве", edit.buf)
		edit:OnKeyDown("LEFT")
		edit:OnKeyDown("DELETE")
		assert.are.equals("Прив", edit.buf)
		edit:Insert("ёлка")
		assert.are.equals("Привёлка", edit.buf)
	end)

	it("reassembles a Cyrillic letter delivered as separate UTF-8 bytes", function()
		local edit = new("EditControl"):EditControl(nil, { 0, 0, 200, 20 }, "")
		edit.shown = true
		edit.enabled = true
		edit.hasFocus = true
		local letter = "Я"
		edit:OnChar(letter:sub(1, 1))
		assert.are.equals("", edit.buf)
		edit:OnChar(letter:sub(2, 2))
		assert.are.equals("Я", edit.buf)
	end)

	it("validates UTF-8 paths used for Russian build names", function()
		local Utf8Fs = LoadModule("Modules/Utf8Fs")
		assert.is_true(Utf8Fs.IsValidUtf8("Сборка ведьмы.xml"))
		assert.is_false(Utf8Fs.IsValidUtf8("\255\254.xml"))
		assert.are.equals("ascii.xml", Utf8Fs.DisplayName("ascii.xml"))
	end)
end)
