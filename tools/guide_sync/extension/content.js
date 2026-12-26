// Path of Building RU guide overlay.
//
// Puts Russian text from translations_data.js (prepared by guide_sync with Ollama
// before gameplay) and from glossary_data.js (src/L10n/ru_exact.tsv + ru_stats.tsv)
// onto the live guide page. Runs on the CPU only and never calls a language model.
//
// Only Text node values are changed. Elements are never added, moved or removed
// inside the page, so React keeps working; when React re-renders, the
// MutationObserver puts the translation back.
(() => {
	'use strict';
	const root = globalThis;
	if (root.__pobRuOverlay && typeof root.__pobRuOverlay.reinit === 'function') {
		root.__pobRuOverlay.reinit();
		return;
	}

	const MARK_SPLIT_RE = /(⟦\/?\d+⟧)/;
	const MARK_RE = /^⟦(\/?)(\d+)⟧$/;
	const MARK_ANY_RE = /⟦\/?\d+⟧/g;
	const ZERO_WIDTH_RE = /[\u200B-\u200D\uFEFF]/g;
	const WS_RE = /\s+/g;
	const LATIN_RE = /[A-Za-z]/;
	// Same capture as glossary.py STAT_NUMBER_RE and Modules/L10n.lua.
	const STAT_NUMBER_RE = /\(\s*[+-]?\d+(?:\.\d+)?\s*[-\u2013]+\s*[+-]?\d+(?:\.\d+)?\s*\)|\d+(?:\.\d+)?/g;
	const ROMAN_SUFFIX_RE = /^(.*\S)\s+(I{1,3}|IV|V)$/;
	const SKIP_TAGS = new Set([
		'SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'TEXTAREA', 'INPUT', 'SELECT', 'OPTION',
		'CODE', 'PRE', 'KBD', 'SVG', 'CANVAS', 'IFRAME', 'OBJECT', 'EMBED', 'MATH',
	]);
	// Same set as overlay.py CONTAINER_TAGS: an element without these below it is one "line".
	const CONTAINER_SELECTOR = [
		'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'td', 'th', 'figcaption', 'blockquote',
		'dt', 'dd', 'summary', 'pre', 'caption', 'legend', 'label', 'html', 'body', 'div',
		'section', 'article', 'main', 'aside', 'header', 'footer', 'nav', 'ul', 'ol', 'dl',
		'table', 'thead', 'tbody', 'tfoot', 'tr', 'details', 'form', 'figure', 'fieldset',
		'button', 'hr',
	].join(',');
	const MAX_RAW_CHARS = 10000;
	const SYNC_FLUSH_LIMIT = 60;
	const HOST_TAG = 'pob-ru-overlay-host';
	const LEGACY_HOST_TAG = 'pob-ru-toggle';
	const STORAGE_KEY = 'pobRuMode';

	// ------------------------------------------------------------ text helpers

	const collapse = (text) => String(text || '').replace(ZERO_WIDTH_RE, '').replace(WS_RE, ' ').trim();
	const normKey = (text) => collapse(text).toLowerCase();

	function statKey(text) {
		const tokens = [];
		const key = normKey(collapse(text).replace(STAT_NUMBER_RE, (match) => {
			tokens.push(match);
			return '#';
		}));
		return { key, tokens };
	}

	function fillTemplate(template, tokens) {
		let i = 0;
		return String(template).replace(/#/g, () => (i < tokens.length ? tokens[i++] : '#'));
	}

	// ------------------------------------------------------------ glossary

	const glossary = root.__POB_RU_GLOSSARY || { exact: {}, stats: {} };
	const exact = new Map();
	const exactLower = new Map();
	const stats = new Map();
	for (const [key, value] of Object.entries(glossary.exact || {})) {
		exact.set(key, value);
		const lower = key.toLowerCase();
		if (!exactLower.has(lower)) {
			exactLower.set(lower, value);
		}
	}
	for (const [key, value] of Object.entries(glossary.stats || {})) {
		stats.set(key, value);
	}

	function lookupExact(text) {
		const core = collapse(text);
		if (core.length < 2 || !LATIN_RE.test(core)) {
			return null;
		}
		const hit = exact.get(core) || exactLower.get(core.toLowerCase());
		if (hit) {
			return hit;
		}
		const roman = ROMAN_SUFFIX_RE.exec(core);
		if (roman) {
			const base = exact.get(roman[1]) || exactLower.get(roman[1].toLowerCase());
			if (base) {
				return base + ' ' + roman[2];
			}
		}
		const last = core.charAt(core.length - 1);
		if (core.length > 2 && (last === ':' || last === '.' || last === '?')) {
			const base = exactLower.get(core.slice(0, -1).trimEnd().toLowerCase());
			if (base) {
				return base + last;
			}
		}
		return null;
	}

	function lookupStat(text) {
		const { key, tokens } = statKey(text);
		if (!key) {
			return null;
		}
		let template = stats.get(key);
		if (template !== undefined) {
			return fillTemplate(template, tokens);
		}
		if (key.charAt(0) === '+') {
			template = stats.get(key.slice(1));
			if (template !== undefined) {
				return '+' + fillTemplate(template, tokens);
			}
		}
		return null;
	}

	const resolveGlossary = (text) => lookupExact(text) || lookupStat(text);

	// "One Hand Sword, Two Hand Sword" (as Modules/L10n.lua translateCommaList): every item must be known.
	function resolveCommaList(text) {
		const parts = collapse(text).split(/\s*,\s*/);
		if (parts.length < 2) {
			return null;
		}
		const out = [];
		for (const part of parts) {
			const ru = lookupExact(part);
			if (!ru) {
				return null;
			}
			out.push(ru);
		}
		return out.join(', ');
	}

	// Tooltip rows such as "Cost: (7-49) Mana per second": translate the label even when
	// the value has no glossary entry. Long English values are left to the full-line rules.
	const LABEL_LINE_RE = /^([A-Za-z][A-Za-z' ]{0,40}?)\s*:\s*(.*)$/;
	function resolveLabelLine(text) {
		const match = LABEL_LINE_RE.exec(collapse(text));
		if (!match) {
			return null;
		}
		const label = lookupExact(match[1]);
		if (!label) {
			return null;
		}
		const value = match[2];
		const valueRu = value ? (resolveGlossary(value) || resolveCommaList(value)) : '';
		if (!valueRu && (value.match(/[A-Za-z]{2,}/g) || []).length > 3) {
			return null;
		}
		return label + ': ' + (valueRu || value);
	}

	const resolveLine = (text) => resolveGlossary(text) || resolveCommaList(text) || resolveLabelLine(text);

	// Translation template "Use ⟦1⟧Огненный шар⟦/1⟧ ..." -> [{k: null, text}, {k: 1, text}, ...]
	function parseTemplate(template) {
		const seq = [];
		let current = null;
		for (const piece of String(template).split(MARK_SPLIT_RE)) {
			const mark = MARK_RE.exec(piece);
			if (mark) {
				current = mark[1] ? null : Number(mark[2]);
				continue;
			}
			if (!piece) {
				continue;
			}
			const prev = seq[seq.length - 1];
			if (prev && prev.k === current) {
				prev.text += piece;
			} else {
				seq.push({ k: current, text: piece });
			}
		}
		return seq;
	}

	// ------------------------------------------------------------ DOM state

	let entries = new Map();
	let mode = 'ru';
	let launchId = '';
	let startGen = 0;
	let observer = null;
	let timer = 0;
	let flushCount = 0;
	let pillButton = null;
	const queue = new Set();
	const originals = new Map();
	const applied = new WeakMap();

	const originalOf = (node) => (originals.has(node) ? originals.get(node) : node.data);

	function isSkipped(el) {
		if (!el || el.nodeType !== 1) {
			return false;
		}
		return SKIP_TAGS.has(el.tagName.toUpperCase()) || el.localName === HOST_TAG || el.localName === LEGACY_HOST_TAG || el.isContentEditable === true;
	}

	function textOf(node, limit) {
		const max = limit || Infinity;
		let out = '';
		const walk = (n) => {
			if (out.length > max) {
				return;
			}
			if (n.nodeType === 3) {
				out += originalOf(n);
				return;
			}
			if (n.nodeType !== 1 || isSkipped(n)) {
				return;
			}
			if (n.tagName === 'BR') {
				out += ' ';
				return;
			}
			for (let c = n.firstChild; c; c = c.nextSibling) {
				walk(c);
			}
		};
		walk(node);
		return out;
	}

	function hasText(node) {
		if (node.nodeType === 3) {
			return originalOf(node).trim() !== '';
		}
		if (node.nodeType !== 1 || isSkipped(node)) {
			return false;
		}
		for (let c = node.firstChild; c; c = c.nextSibling) {
			if (hasText(c)) {
				return true;
			}
		}
		return false;
	}

	function textNodesOf(el) {
		const out = [];
		const walk = (n) => {
			if (n.nodeType === 3) {
				out.push(n);
			} else if (n.nodeType === 1 && !isSkipped(n)) {
				for (let c = n.firstChild; c; c = c.nextSibling) {
					walk(c);
				}
			}
		};
		walk(el);
		return out;
	}

	function setText(node, value) {
		if (!originals.has(node)) {
			originals.set(node, node.data);
		}
		applied.set(node, value);
		if (node.data !== value) {
			node.data = value;
		}
	}

	function keepEdges(original, value) {
		const lead = /^\s*/.exec(original)[0];
		const trail = /\s*$/.exec(original)[0];
		return lead + String(value).trim() + trail;
	}

	// Put value into the first non-blank text node of el and blank the rest.
	function setElementText(el, value) {
		const nodes = textNodesOf(el).filter((n) => originalOf(n).trim() !== '');
		if (!nodes.length) {
			return false;
		}
		setText(nodes[0], keepEdges(originalOf(nodes[0]), value));
		for (let i = 1; i < nodes.length; i++) {
			setText(nodes[i], '');
		}
		return true;
	}

	// Same rule as overlay.py _unwrap.
	function unwrap(el) {
		for (;;) {
			let ownText = false;
			let only = null;
			let count = 0;
			for (let c = el.firstChild; c; c = c.nextSibling) {
				if (c.nodeType === 3) {
					if (originalOf(c).trim()) {
						ownText = true;
					}
				} else if (c.nodeType === 1 && !isSkipped(c) && c.tagName !== 'BR' && hasText(c)) {
					only = c;
					count++;
				}
			}
			if (ownText || count !== 1) {
				return el;
			}
			el = only;
		}
	}

	function applyEntry(target, entry) {
		const el = unwrap(target);
		const ru = typeof entry === 'string' ? entry : entry[0];
		const slotsEn = typeof entry === 'string' ? [] : entry.slice(1);
		const seq = parseTemplate(ru);

		// Attribute-less spans are plain text runs (overlay.py _is_bare_span): look inside them.
		const kids = [];
		const addKids = (parent) => {
			for (let c = parent.firstChild; c; c = c.nextSibling) {
				if (c.nodeType === 3) {
					kids.push({ node: c, isText: true, slot: null });
				} else if (c.nodeType === 1 && !isSkipped(c) && c.tagName !== 'BR' && hasText(c)) {
					if (c.localName === 'span' && c.attributes.length === 0) {
						addKids(c);
					} else {
						kids.push({ node: c, isText: false, slot: null });
					}
				}
			}
		};
		addKids(el);

		const inTemplate = new Set(seq.filter((item) => item.k !== null).map((item) => item.k));
		slotsEn.forEach((english, i) => {
			const k = i + 1;
			if (!inTemplate.has(k)) {
				return;
			}
			const want = normKey(english);
			for (const kid of kids) {
				if (!kid.isText && kid.slot === null && normKey(textOf(kid.node)) === want) {
					kid.slot = k;
					return;
				}
			}
		});
		const found = new Set(kids.filter((kid) => kid.slot !== null).map((kid) => kid.slot));

		// Template text between found slots; text of missing slots stays inline.
		const chunks = [''];
		const slotText = new Map();
		for (const item of seq) {
			if (item.k !== null && found.has(item.k) && !slotText.has(item.k)) {
				slotText.set(item.k, item.text);
				chunks.push('');
			} else {
				chunks[chunks.length - 1] += item.text;
			}
		}
		// DOM holders between found slots, in page order.
		const groups = [[]];
		const domSlots = [];
		for (const kid of kids) {
			if (kid.slot !== null) {
				domSlots.push(kid);
				groups.push([]);
			} else {
				groups[groups.length - 1].push(kid);
			}
		}

		chunks.forEach((chunk, i) => {
			const group = groups[i] || [];
			const filled = group.filter((kid) => (kid.isText ? originalOf(kid.node).trim() !== '' : true));
			let holder = filled.find((kid) => kid.isText) || filled[0] || group.find((kid) => kid.isText);
			if (!holder) {
				if (chunk.trim()) {
					const neighbour = i > 0 ? domSlots[i - 1] : domSlots[0];
					if (neighbour) {
						const prev = slotText.get(neighbour.slot) || '';
						slotText.set(neighbour.slot, i > 0 ? prev + chunk : chunk + prev);
					}
				}
				return;
			}
			if (holder.isText) {
				setText(holder.node, chunk);
			} else {
				setElementText(holder.node, chunk);
			}
			for (const kid of filled) {
				if (kid === holder) {
					continue;
				}
				if (kid.isText) {
					setText(kid.node, '');
				} else {
					setElementText(kid.node, '');
				}
			}
		});
		for (const kid of domSlots) {
			setElementText(kid.node, slotText.get(kid.slot) || '');
		}
	}

	function translateTextNode(node) {
		const original = originalOf(node);
		if (!LATIN_RE.test(original) || isSkipped(node.parentElement)) {
			return;
		}
		let value = entries.get(normKey(original));
		if (Array.isArray(value)) {
			value = value[0].replace(MARK_ANY_RE, '');
		}
		value = value || resolveLine(original);
		if (value) {
			setText(node, keepEdges(original, value));
		}
	}

	function isLine(el) {
		return !el.querySelector(CONTAINER_SELECTOR);
	}

	function scan(node) {
		if (node.nodeType === 3) {
			translateTextNode(node);
			return;
		}
		if (node.nodeType !== 1 || isSkipped(node)) {
			return;
		}
		const raw = textOf(node, MAX_RAW_CHARS);
		if (raw.length <= MAX_RAW_CHARS) {
			if (!LATIN_RE.test(raw)) {
				return;
			}
			const key = normKey(raw);
			const entry = entries.get(key);
			if (entry !== undefined) {
				applyEntry(node, entry);
				return;
			}
			if (isLine(node)) {
				const value = resolveLine(raw);
				if (value) {
					applyEntry(node, value);
					return;
				}
			}
		}
		for (let c = node.firstChild; c; c = c.nextSibling) {
			scan(c);
		}
	}

	// Re-translate from the outermost nearby ancestor whose English text is a known paragraph.
	function anchorFor(el) {
		let anchor = el;
		let cur = el;
		for (let depth = 0; depth < 6 && cur.parentElement; depth++) {
			cur = cur.parentElement;
			if (cur === document.body || cur === document.documentElement) {
				break;
			}
			const raw = textOf(cur, MAX_RAW_CHARS);
			if (raw.length > MAX_RAW_CHARS) {
				break;
			}
			if (entries.has(normKey(raw))) {
				anchor = cur;
			}
		}
		return anchor;
	}

	function collect(records) {
		for (const r of records) {
			if (r.type === 'characterData') {
				const t = r.target;
				if (applied.has(t) && applied.get(t) === t.data) {
					continue;
				}
				originals.delete(t);
				applied.delete(t);
				if (t.parentElement) {
					queue.add(t.parentElement);
				}
			} else if (r.type === 'childList') {
				for (const n of r.addedNodes) {
					if (n.nodeType === 1 && n.localName !== HOST_TAG && n.localName !== LEGACY_HOST_TAG) {
						queue.add(n);
					} else if (n.nodeType === 3 && r.target.nodeType === 1) {
						queue.add(r.target);
					}
				}
				if (r.removedNodes.length && r.target.nodeType === 1 && r.target.localName !== 'html') {
					queue.add(r.target);
				}
			}
		}
	}

	function prune() {
		flushCount++;
		if (originals.size < 4000 || flushCount % 50 !== 0) {
			return;
		}
		for (const node of originals.keys()) {
			if (!node.isConnected) {
				originals.delete(node);
			}
		}
	}

	function flush() {
		if (timer) {
			clearTimeout(timer);
			timer = 0;
		}
		if (mode !== 'ru') {
			queue.clear();
			return;
		}
		if (observer) {
			collect(observer.takeRecords());
		}
		const items = Array.from(queue);
		queue.clear();
		for (const el of items) {
			if (el.isConnected && !isSkipped(el)) {
				scan(anchorFor(el));
			}
		}
		if (observer) {
			observer.takeRecords();
		}
		prune();
	}

	function schedule() {
		if (!timer) {
			timer = setTimeout(flush, 40);
		}
	}

	function restoreAll() {
		for (const [node, original] of originals) {
			if (node.isConnected && node.data === applied.get(node)) {
				node.data = original;
			}
		}
		originals.clear();
	}

	function setMode(next, persist) {
		mode = next === 'en' ? 'en' : 'ru';
		if (observer) {
			observer.disconnect();
		}
		queue.clear();
		if (mode === 'en') {
			restoreAll();
		} else if (document.body) {
			scan(document.body);
			if (!observer) {
				// Observer callbacks run before the next paint: translating small changes here
				// means tooltips and tab switches never flash English. Big bursts wait a frame.
				observer = new MutationObserver((records) => {
					if (mode !== 'ru') {
						return;
					}
					collect(records);
					if (queue.size <= SYNC_FLUSH_LIMIT) {
						flush();
					} else {
						schedule();
					}
				});
			}
			observer.observe(document.documentElement, { subtree: true, childList: true, characterData: true });
		}
		updatePill();
		if (persist) {
			writeStoredMode({ launch: launchId, mode });
		}
	}

	// ------------------------------------------------------------ RU / EN pill

	function updatePill() {
		if (!pillButton) {
			return;
		}
		for (const span of pillButton.querySelectorAll('span')) {
			span.className = span.dataset.mode === mode ? 'on' : '';
		}
		pillButton.title = mode === 'ru'
			? 'Показать оригинал (English)'
			: 'Показать перевод (Русский)';
	}

	function overlayHost() {
		if (!document.querySelector) {
			return null;
		}
		return document.querySelector(HOST_TAG) || document.querySelector(LEGACY_HOST_TAG);
	}

	function makePill() {
		if (pillButton || overlayHost()) {
			updatePill();
			return;
		}
		const host = document.createElement(HOST_TAG);
		host.style.cssText = 'all: initial; position: fixed; right: 14px; bottom: 14px; z-index: 2147483647;';
		const shadow = host.attachShadow({ mode: 'closed' });
		shadow.innerHTML = `<style>
			button {
				display: flex; gap: 2px; align-items: center; padding: 3px; margin: 0;
				font: 600 11px/1 system-ui, -apple-system, "Segoe UI", sans-serif; letter-spacing: .05em;
				color: #d8d8d8; background: rgba(18, 18, 22, .82); cursor: pointer;
				border: 1px solid rgba(255, 255, 255, .16); border-radius: 999px;
				box-shadow: 0 2px 10px rgba(0, 0, 0, .35); opacity: .6; transition: opacity .15s;
			}
			button:hover, button:focus-visible { opacity: 1; outline: none; }
			span { padding: 4px 8px; border-radius: 999px; }
			span.on { background: #c8a35a; color: #141414; }
		</style><button type="button"><span data-mode="ru">RU</span><span data-mode="en">EN</span></button>`;
		pillButton = shadow.querySelector('button');
		pillButton.addEventListener('click', () => setMode(mode === 'ru' ? 'en' : 'ru', true));
		document.documentElement.appendChild(host);
		updatePill();
	}

	// ------------------------------------------------------------ start

	async function loadData() {
		let data = root.__POB_RU_TRANSLATIONS || {};
		try {
			// translations_data.json is re-read from disk, so a guide synced while this
			// browser profile is still open shows up after a page reload.
			const response = await fetch(chrome.runtime.getURL('translations_data.json'), { cache: 'no-store' });
			if (response.ok) {
				const fresh = await response.json();
				if (fresh && typeof fresh.entries === 'object') {
					data = fresh;
				}
			}
		} catch (err) {
			// Keep the copy bundled in translations_data.js.
		}
		return data;
	}

	async function readStoredMode() {
		try {
			if (root.chrome && chrome.storage && chrome.storage.local) {
				const stored = (await chrome.storage.local.get(STORAGE_KEY))[STORAGE_KEY];
				if (stored && stored.launch === launchId && (stored.mode === 'en' || stored.mode === 'ru')) {
					return stored.mode;
				}
			}
		} catch (err) {
			// Extension storage is unavailable after a CDP inject.
		}
		try {
			const raw = root.localStorage && localStorage.getItem(STORAGE_KEY);
			if (!raw) {
				return null;
			}
			const stored = JSON.parse(raw);
			if (stored && stored.launch === launchId && (stored.mode === 'en' || stored.mode === 'ru')) {
				return stored.mode;
			}
		} catch (err) {
			// Private mode or blocked storage: keep the launch default.
		}
		return null;
	}

	function writeStoredMode(payload) {
		try {
			if (root.chrome && chrome.storage && chrome.storage.local) {
				chrome.storage.local.set({ [STORAGE_KEY]: payload }).catch(() => {});
				return;
			}
		} catch (err) {
			// Fall through to localStorage.
		}
		try {
			if (root.localStorage) {
				localStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
			}
		} catch (err) {
			// Ignore quota / private-mode failures; the pill still works for this page.
		}
	}

	async function applyLaunch() {
		const data = await loadData();
		entries = new Map(Object.entries(data.entries || {}));
		launchId = String(data.launch || '');
		let initial = data.defaultMode === 'en' ? 'en' : 'ru';
		const stored = await readStoredMode();
		if (stored) {
			initial = stored;
		}
		mode = initial;
		return initial;
	}

	function startOverlay(initial) {
		makePill();
		setMode(initial, false);
	}

	async function init() {
		const gen = ++startGen;
		const initial = await applyLaunch();
		if (gen !== startGen) {
			return;
		}
		// Maxroll often stays "interactive" for >10s because of ads; do not wait for window load.
		const start = () => setTimeout(() => {
			if (gen === startGen) {
				startOverlay(initial);
			}
		}, 250);
		if (document.readyState !== 'loading') {
			start();
		} else {
			document.addEventListener('DOMContentLoaded', start, { once: true });
		}
	}

	async function reinit() {
		startGen++;
		const initial = await applyLaunch();
		startOverlay(initial);
	}

	root.__pobRuOverlay = {
		normKey,
		statKey,
		fillTemplate,
		lookupExact,
		lookupStat,
		resolve: resolveGlossary,
		resolveLine,
		parseTemplate,
		setEntries(map) {
			entries = new Map(Object.entries(map || {}));
		},
		setMode,
		reinit,
		get mode() {
			return mode;
		},
	};

	function boot() {
		if (root.__pobRuOverlayBooted) {
			return;
		}
		if (typeof document === 'undefined' || !document.documentElement) {
			return;
		}
		root.__pobRuOverlayBooted = true;
		init();
	}

	if (typeof document !== 'undefined') {
		boot();
		if (!root.__pobRuOverlayBooted) {
			// Page.addScriptToEvaluateOnNewDocument can run before <html> exists.
			const waitForRoot = () => boot();
			document.addEventListener('readystatechange', waitForRoot);
			setTimeout(waitForRoot, 0);
		}
	}
})();
