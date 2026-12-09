// 메뉴 텍스트 파서 (docs/ai/PARSER_RULES.md, app/menu_parser.py 와 같은 규칙/순서)
// 출력: [{raw_text, price_text, price_value}]. 브라우저에서는 window.parseMenuText, node에서는 module.exports.
(function (root) {
  "use strict";
  const MIN_PRICE = 100, MAX_PRICE = 999999, MAX_NAME_LEN = 80, MAX_NOPRICE_LINE_LEN = 30;

  const LEADER_RE = /[·•…․‥.\-_~=*─━═▪■□◆◇○●▶▷▲△▼▽]{2,}/g;
  const BULLET_RE = /^[\s\-*•·▪■□◆◇○●▶▷▲△▼▽☆★※#>+]+/;
  const NUMBERING_RE = /^[0-9]{1,2}\s*[.)]\s+(?=[가-힣A-Za-z])/;
  const HAS_HANGUL = /[가-힣]/;
  const LETTER_RE = /[가-힣a-zA-Z]/;
  const DIGIT_NOISE_RE = /(?<![0-9A-Za-z가-힣])[0-9OoIl|][0-9OoIl|,.]*(?:(?![A-Za-z가-힣])|(?=원))/g;
  const NOTE_START_RE = /^[※*]/;
  const ALL_PAREN_RE = /^[(\[（【<].*[)\]）】>]$/;
  const HEADER_WRAP_RE = /^(?:[\[<【\-=~*#]+)\s*[^\]>】]*\s*(?:[\]>】\-=~*#]+)$/;
  const SPACED_HANGUL_RE = /^(?:[가-힣]\s+){2,}[가-힣]$/;
  const JAMO_TOKEN_RE = /^[ㄱ-ㅎㅏ-ㅣ\u1100-\u11ff]+$/;
  const FRACTION_RE = /[0-9]+\s*\/\s*[0-9]+/g;
  const TRAIL_PAREN_RE = /\s*[(（]\s*(?:소|중|대|특|보통|곱빼기|[0-9]+\s*인\s*(?:분|용)?|국내산|국산|[가-힣]{1,4}산|[0-9/.,~\s]*(?:개|g|ml|L|㎖|인분)?)\s*[)）]\s*$/;
  const SINGLE_OR_SYMBOL_RE = /^(?:[A-Za-z]|[^\p{L}\p{N}_가-힣]+)$/u;

  const NUM = "(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{4,6})";
  const PRICE_RE = new RegExp(
    "(?<![0-9.,/])(?:₩|\\\\|KRW|W)?\\s*" +
    "(?:(?<thou>[0-9]{1,3}\\.[0-9]{3})|(?<dec>[0-9]{1,2}\\.[0-9]{1,2})|(?<num>" + NUM + "))" +
    "\\s*(?:원|won|WON|KRW|₩)?(?![0-9.,/A-Za-z가-힣])", "g");
  const KOR_UNIT_RE = /(?<![0-9.,/])(?:(?<man>[0-9]+(?:\.[0-9]+)?)\s*만\s*(?:(?<mcheon>[0-9]+(?:\.[0-9]+)?)\s*천)?|(?<cheon>[0-9]+(?:\.[0-9]+)?)\s*천)\s*원?(?![가-힣])/g;

  const cps = (s) => Array.from(s);
  const cpLen = (s) => cps(s).length;
  // Python round(): 반올림 half-even
  function pyRound(x) {
    const f = Math.floor(x), d = x - f;
    if (Math.abs(d - 0.5) < 1e-9) return f % 2 === 0 ? f : f + 1;
    return Math.round(x);
  }
  function stripChars(s, set) {
    const a = cps(s);
    let i = 0, j = a.length;
    while (i < j && set.includes(a[i])) i++;
    while (j > i && set.includes(a[j - 1])) j--;
    return a.slice(i, j).join("");
  }

  function normalize(line) {
    line = line.normalize("NFKC");
    line = line.replace(/[\u200b-\u200f\ufeff\t]/g, " ").replace(/\uffe6/g, "₩");
    return line.replace(DIGIT_NOISE_RE, (tok) => {
      if (!/[0-9]/.test(tok) || cpLen(tok) < 4) return tok;
      return tok.replace(/[Oo]/g, "0").replace(/[Il|]/g, "1");
    });
  }

  function findPrice(text) {
    let best = null;
    for (const m of text.matchAll(PRICE_RE)) {
      const g = m.groups;
      let v;
      if (g.thou) v = parseInt(g.thou.replace(".", ""), 10);
      else if (g.dec) v = pyRound(parseFloat(g.dec) * 1000);
      else v = parseInt(g.num.replace(/,/g, ""), 10);
      if (v >= MIN_PRICE && v <= MAX_PRICE) { best = [m.index, m.index + m[0].length, v]; break; }
    }
    for (const m of text.matchAll(KOR_UNIT_RE)) {
      const g = m.groups;
      let v;
      if (g.man) v = pyRound(parseFloat(g.man) * 10000 + parseFloat(g.mcheon || "0") * 1000);
      else v = pyRound(parseFloat(g.cheon) * 1000);
      if (v >= MIN_PRICE && v <= MAX_PRICE && (best === null || m.index < best[0])) {
        best = [m.index, m.index + m[0].length, v];
        break;
      }
    }
    return best;
  }

  function cleanName(name) {
    name = name.replace(FRACTION_RE, (m) => m.replace(/ /g, ""));
    name = name.replace(/\s+/g, " ");
    let tokens = name.split(" ");
    if (HAS_HANGUL.test(name)) {
      tokens = tokens.filter((t) => !JAMO_TOKEN_RE.test(t) && !["|", "l", "I", "ㅣ"].includes(t));
      while (tokens.length && SINGLE_OR_SYMBOL_RE.test(tokens[0])) tokens.shift();
      while (tokens.length && SINGLE_OR_SYMBOL_RE.test(tokens[tokens.length - 1])) tokens.pop();
    }
    name = stripChars(tokens.join(" ").trim(), " -:|/\\,.·•~_=*'\"`");
    const trimmed = name.replace(TRAIL_PAREN_RE, "").trim();
    const hangulCount = (trimmed.match(/[가-힣]/g) || []).length;
    if (hangulCount >= 2 || (!HAS_HANGUL.test(name) && cpLen(trimmed) >= 3)) name = trimmed;
    name = stripChars(name.replace(/\(\s*\)|（\s*）/g, "").trim(), " -:|/\\,.·•~_=*");
    return cps(name).slice(0, MAX_NAME_LEN).join("");
  }

  function validName(name) {
    if (!name || !LETTER_RE.test(name)) return false;
    if (HAS_HANGUL.test(name)) return true;
    return (name.match(/[A-Za-z]/g) || []).length >= 3;
  }

  function noiseRatioOk(line) {
    const s = cps(line.replace(/\s+/g, ""));
    if (!s.length) return false;
    const good = s.filter((c) => /[\p{L}\p{N}]/u.test(c) || (c >= "가" && c <= "힣") || ",.원₩()/".includes(c)).length;
    return good / s.length >= 0.5;
  }

  const fmt = (v) => v.toLocaleString("en-US") + "원";

  function parseMenuText(rawText) {
    const items = [];
    if (!rawText) return items;
    let priceRun = [];
    const tail = []; // 가격이 아직 없는 마지막 연속 항목의 인덱스

    function flushPrices() {
      const run = priceRun;
      priceRun = [];
      if (!run.length || !tail.length) return;
      let targets;
      if (run.length === 1) targets = tail.slice(-1);
      else if (tail.length >= run.length) targets = tail.slice(tail.length - run.length);
      else return;
      targets.forEach((ti, k) => {
        items[ti].price_value = run[k];
        items[ti].price_text = fmt(run[k]);
        tail.splice(tail.indexOf(ti), 1);
      });
    }

    const lines = String(rawText).split(/\r\n|[\n\r\u000b\u000c\u001c-\u001e\u0085\u2028\u2029]/);
    for (const rawLine of lines) {
      let line = normalize(rawLine).trim();
      if (cpLen(line) < 2 && !/^[0-9]+$/.test(line)) continue;
      if (!line) continue;

      const pre = line;
      line = line.replace(LEADER_RE, " ");
      if (!NOTE_START_RE.test(line)) line = line.replace(BULLET_RE, "").trim();
      if (NOTE_START_RE.test(line)) continue;
      line = line.replace(NUMBERING_RE, "").trim();
      if (!line || !noiseRatioOk(line)) continue;

      const price = findPrice(line);

      if (price && !LETTER_RE.test(line.slice(0, price[0]) + line.slice(price[1]))) {
        priceRun.push(price[2]);
        continue;
      }
      flushPrices();

      if ([pre, line].some((x) => ALL_PAREN_RE.test(x) || HEADER_WRAP_RE.test(x) || SPACED_HANGUL_RE.test(x))) continue;

      if (price) {
        const before = line.slice(0, price[0]), after = line.slice(price[1]);
        const name = cleanName(LETTER_RE.test(before) ? before : after);
        if (validName(name) && cpLen(name) >= 2) {
          items.push({ raw_text: name, price_text: fmt(price[2]), price_value: price[2] });
          tail.length = 0;
        }
        continue;
      }

      const L = cpLen(line);
      if (L > MAX_NOPRICE_LINE_LEN || (/[.。]$|(?:다|요|니다)[.!]?$/.test(line) && L > 12)) continue;
      const name = cleanName(line);
      if (validName(name) && cpLen(name) >= 2) {
        items.push({ raw_text: name, price_text: "", price_value: null });
        tail.push(items.length - 1);
      }
    }
    flushPrices();
    return items;
  }

  root.parseMenuText = parseMenuText;
  if (typeof module !== "undefined" && module.exports) module.exports = { parseMenuText };
})(typeof window !== "undefined" ? window : globalThis);
