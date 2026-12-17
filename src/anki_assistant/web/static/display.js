/* Display transforms: field rendering, cloze hiding, Markdown + math, text helpers.
   Loaded after state.js (needs esc, unescapeHtml); before render.js and ws-render.js. */

"use strict";

/* JS port of render.py::render_field — display only, never sent back to Anki. */
const _CTX_RE = /^\s*<div\s+class\s*=\s*"context"\s*>([\s\S]*?)<\/div\s*>/i;
/* A pasted picture is held out of the flatten/escape steps as this marker (NUL is stripped from
   the input, so a note cannot forge it), then swapped for an <img> written here. */
const _PIC_RE = /\u0000(\d+)\u0000/g;

/* A table tag of the note, opening or closing, with whatever attributes it carries. It is held
   out of the flatten/escape steps as a NUL marker too, then swapped for the bare tag: the
   note's attributes never reach the output. */
const _TABLE_TAG_RE = /<(\/?)(table|thead|tbody|tfoot|tr|th|td)(?=[\s/>])[^>]*>/gi;
const _TABLE_MARK = "\\u0000(\\/?)(table|thead|tbody|tfoot|tr|th|td)\\u0000";
/* The elements each table element may sit in; "" is « outside any table ». */
const _TABLE_PARENTS = {
  table: ["", "td", "th"],
  thead: ["table"],
  tbody: ["table"],
  tfoot: ["table"],
  tr: ["table", "thead", "tbody", "tfoot"],
  td: ["tr"],
  th: ["tr"],
};

/* True when the table tags of `t` nest as a browser expects, every one closed. An unclosed or
   misplaced table tag would change how the browser parses the markup that follows the field,
   so such a field gets no table at all. */
function _tablesWellFormed(t) {
  const stack = [];
  for (const m of t.matchAll(_TABLE_TAG_RE)) {
    const name = m[2].toLowerCase();
    if (m[1]) {
      if (stack.pop() !== name) return false;
    } else {
      if (_TABLE_PARENTS[name].indexOf(stack.length ? stack[stack.length - 1] : "") < 0) return false;
      stack.push(name);
    }
  }
  return !stack.length;
}

/* Table tags become markers when the tables are well formed; else one row per line, cells
   separated by a space. */
function _holdTables(t) {
  if (!_tablesWellFormed(t)) {
    return t.replace(_TABLE_TAG_RE, (_m, close, name) => {
      if (!close) return "";
      const n = name.toLowerCase();
      return n === "tr" ? "\n" : n === "td" || n === "th" ? " " : "";
    });
  }
  return t.replace(_TABLE_TAG_RE, (_m, close, name) => "\u0000" + close + name.toLowerCase() + "\u0000");
}

function _imgAttr(tag, name) {
  const re = new RegExp("\\b" + name + "\\s*=\\s*(?:\"([^\"]*)\"|'([^']*)'|([^\\s\">]+))", "i");
  const m = re.exec(tag);
  if (!m) return "";
  return m[1] !== undefined ? m[1] : m[2] !== undefined ? m[2] : m[3];
}

/* `src` when it is a bare file name in Anki's media folder, else null. */
function _mediaName(src) {
  const s = unescapeHtml(src).trim();
  if (!s || s.includes("/") || s.includes("\\") || s === "." || s === "..") return null;
  return s;
}

function _pictureTag(name) {
  return '<img src="/api/media/' + esc(encodeURIComponent(name)) + '" alt="" class="field-img">';
}

function renderField(raw) {
  let t = String(raw === null || raw === undefined ? "" : raw).replace(/\u0000/g, "");
  // Extract context header before stripping tags so we can re-wrap it.
  let ctx = "";
  const cm = _CTX_RE.exec(t);
  if (cm) {
    ctx = cm[1];
    t = t.slice(cm[0].length);
  }
  t = t.replace(/<br\s*\/?>/gi, "\n");
  t = t.replace(/<\/(p|div|li)\s*>/gi, "\n");
  const pictures = [];
  t = t.replace(/<img\b[^>]*>/gi, (m) => {
    const alt = _imgAttr(m, "alt");
    if (alt.trim()) return alt;
    const name = _mediaName(_imgAttr(m, "src"));
    if (name === null) return "[image]";
    pictures.push(name);
    return "\u0000" + (pictures.length - 1) + "\u0000";
  });
  t = _holdTables(t);
  t = t.replace(/<[^>]+>/g, "");
  t = unescapeHtml(t);
  t = esc(t.trim());
  t = t.replace(/\{\{c(\d+)::([\s\S]*?)(?:::([\s\S]*?))?\}\}/g, (_m, n, answer, hint) => {
    // Neither a picture nor a table tag can sit inside an attribute.
    const h = hint
      ? hint.replace(_PIC_RE, "[image]").replace(new RegExp("(?:" + _TABLE_MARK + ")+", "g"), " ")
      : "";
    return `<span class="cloze" data-n="${n}"${h ? ` data-hint="${h}"` : ""}>${answer}</span>`;
  });
  t = t.replace(_PIC_RE, (_m, i) => _pictureTag(pictures[Number(i)]));
  // Whitespace next to a table tag goes with it: a <br> between two rows would be moved out
  // of the table by the browser.
  t = t.replace(new RegExp("\\s*" + _TABLE_MARK + "\\s*", "g"), "<$1$2>");
  let out = t.replace(/\n/g, "<br>");
  if (ctx) {
    const ctxText = esc(unescapeHtml(ctx.replace(/<[^>]+>/g, "")).trim());
    out = `<span class="context">${ctxText}</span><br>${out}`;
  }
  return out;
}

/* ---------- question state (specs/review.md#question-state) ---------- */

/* Cloze numbers of the flagged cards: card `ord` is the card hiding cloze c{ord+1}. */
function flaggedClozes(n) {
  return ((n && n.flagged_cards) || []).map((c) => (c.ord || 0) + 1);
}

const _CLOZE_SPAN = /<span class="cloze" data-n="(\d+)"( data-hint="([^"]*)")?>[\s\S]*?<\/span>/g;

/* Rendered field HTML with the given clozes replaced by `[…]` / `[hint]`, as on Anki's question side. */
function hideClozes(html, ns) {
  return String(html || "").replace(_CLOZE_SPAN, (m, n, _attr, hint) => {
    if (ns.indexOf(Number(n)) < 0) return m;
    return `<span class="cloze hidden" data-n="${n}">[${hint || "…"}]</span>`;
  });
}

/* ---------- text helpers ---------- */

/* Plain text (no markup at all), used for the reason callout and previews. */
function plainText(raw) {
  return unescapeHtml(
    String(raw === null || raw === undefined ? "" : raw)
      .replace(/<br\s*\/?>/gi, "\n")
      .replace(/<\/(p|div|li)\s*>/gi, "\n")
      .replace(/<[^>]+>/g, ""),
  ).trim();
}

const short = (id) => "#" + String(id).slice(-4);

/* The flag messages of a note (specs/notes.md#flag-message), one line each:
   « c2 · 17/12 14:05 · text ». `labelled`: whether to name the card (a note with several). */
function flagMessagesHtml(messages, labelled) {
  if (!messages || !messages.length) return "";
  const two = (n) => String(n).padStart(2, "0");
  return (
    '<ul class="flag-messages">' +
    messages
      .map((m) => {
        const d = new Date(m.at);
        const when = two(d.getDate()) + "/" + two(d.getMonth() + 1) + " " + two(d.getHours()) + ":" + two(d.getMinutes());
        return (
          '<li><span class="fm-meta">' + (labelled ? "c" + (m.ord + 1) + " · " : "") + when + "</span> " +
          esc(m.text) + "</li>"
        );
      })
      .join("") +
    "</ul>"
  );
}

function nl2br(s) {
  return esc(s).replace(/\n/g, "<br>");
}

function typesetMath() {
  if (window.MathJax && MathJax.typesetPromise) {
    MathJax.typesetClear && MathJax.typesetClear();
    MathJax.typesetPromise().catch(() => {});
  }
}

/* ---------- chat markdown + math ---------- */

/* marked configuration (runs once, on first call). */
let _markedReady = false;
function ensureMarked() {
  if (_markedReady || !window.marked) return;
  _markedReady = true;
  marked.use({ breaks: true, gfm: true });
}

/* Render Markdown with LaTeX math protection for assistant chat messages.
   Math expressions are extracted before Markdown processing and restored after,
   with dollar-sign delimiters converted to backslash ones that MathJax recognizes. */
function renderMarkdown(text) {
  if (!window.marked) return linkify(text);
  ensureMarked();

  var placeholders = [];
  var src = String(text || "");

  function protect(re, display) {
    src = src.replace(re, function (m) {
      var i = placeholders.length;
      placeholders.push({ text: m, display: display });
      return display
        ? "\n\n<div data-mph=\"" + i + "\"></div>\n\n"
        : "<span data-mph=\"" + i + "\"></span>";
    });
  }

  // Display math first (greedy), then inline — order matters.
  protect(/\$\$([\s\S]+?)\$\$/g, true);
  protect(/\\\[[\s\S]+?\\\]/g, true);
  protect(/\[\$\$\][\s\S]+?\[\/\$\$\]/g, true);
  protect(/(?<![\\$])\$(?!\$|\s)([^$]+?)(?<!\s)\$/g, false);
  protect(/\\\([\s\S]+?\\\)/g, false);
  protect(/\[\$\][\s\S]+?\[\/\$\]/g, false);

  var html = marked.parse(src);

  // Restore math, normalising dollar delimiters to backslash ones.
  html = html.replace(/<(?:div|span) data-mph="(\d+)"><\/(?:div|span)>/g, function (_, id) {
    var p = placeholders[Number(id)];
    var m = p.text;
    if (m.startsWith("$$") && m.endsWith("$$")) return "\\[" + m.slice(2, -2) + "\\]";
    if (m.startsWith("$") && m.endsWith("$")) return "\\(" + m.slice(1, -1) + "\\)";
    return m;
  });

  // External links open in a new tab (citation <a> tags already have target="_blank").
  html = html.replace(/<a href="(https?:\/\/[^"]*)"(?![^>]*target=)/g,
    '<a href="$1" target="_blank" rel="noopener"');

  return html;
}
