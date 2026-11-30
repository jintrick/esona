// フリガナ入力の補助。全ページ共通で、base.html が読み込む（window.Kana として使う）。
//
// ブラウザからは日本語入力の状態（半角カタカナなど）を切り替えられない。
// 代わりに、何を打っても半角カタカナにそろえる:
//   - ローマ字（日本語入力オフ） → 半角カタカナ   yamada → ﾔﾏﾀﾞ
//   - ひらがな・全角カタカナ     → 半角カタカナ   やまだ → ﾔﾏﾀﾞ
//   - 全角の英数字               → 半角
// 打ちかけの子音（「yam」の m など）は、次の文字が来るまでローマ字のまま残す。
(function () {
  'use strict';

  // --- ローマ字 → 全角カタカナ -------------------------------------------------
  const ROMAJI = {
    a: 'ア', i: 'イ', u: 'ウ', e: 'エ', o: 'オ',
    xa: 'ァ', xi: 'ィ', xu: 'ゥ', xe: 'ェ', xo: 'ォ', la: 'ァ', li: 'ィ', lu: 'ゥ', le: 'ェ', lo: 'ォ',
    xya: 'ャ', xyu: 'ュ', xyo: 'ョ', lya: 'ャ', lyu: 'ュ', lyo: 'ョ', xtu: 'ッ', ltu: 'ッ', xtsu: 'ッ',
    wa: 'ワ', wo: 'ヲ', wi: 'ウィ', we: 'ウェ', nn: 'ン', "n'": 'ン',
    shi: 'シ', chi: 'チ', tsu: 'ツ', fu: 'フ', ji: 'ジ',
    sha: 'シャ', shu: 'シュ', sho: 'ショ', she: 'シェ',
    cha: 'チャ', chu: 'チュ', cho: 'チョ', che: 'チェ',
    ja: 'ジャ', ju: 'ジュ', jo: 'ジョ', je: 'ジェ',
    fa: 'ファ', fi: 'フィ', fe: 'フェ', fo: 'フォ',
    thi: 'ティ', dhi: 'ディ', dhu: 'デュ', va: 'ヴァ', vi: 'ヴィ', vu: 'ヴ', ve: 'ヴェ', vo: 'ヴォ',
  };
  const ROWS = {
    k: 'カキクケコ', s: 'サシスセソ', t: 'タチツテト', n: 'ナニヌネノ', h: 'ハヒフヘホ', m: 'マミムメモ',
    y: 'ヤ ユ ヨ', r: 'ラリルレロ', g: 'ガギグゲゴ', z: 'ザジズゼゾ', d: 'ダヂヅデド', b: 'バビブベボ', p: 'パピプペポ',
  };
  const VOWELS = 'aiueo';
  for (const c of Object.keys(ROWS)) {
    VOWELS.split('').forEach((v, i) => {
      const kana = ROWS[c][i];
      if (kana !== ' ') ROMAJI[c + v] = kana;
    });
  }
  // 拗音（キャ・シャ・チャ…）。子音 + y + 母音 → イ段 + 小さいヤユヨ
  const SMALL = { a: 'ャ', u: 'ュ', o: 'ョ', e: 'ェ', i: 'ィ' };
  for (const c of 'kstnhmrgzdbp'.split('')) {
    for (const v of 'auoei'.split('')) ROMAJI[c + 'y' + v] = ROWS[c][1] + SMALL[v];
  }
  Object.assign(ROMAJI, { ti: 'チ', tu: 'ツ', si: 'シ', hu: 'フ', zi: 'ジ', di: 'ヂ', du: 'ヅ',
    sya: 'シャ', syu: 'シュ', syo: 'ショ', tya: 'チャ', tyu: 'チュ', tyo: 'チョ', zya: 'ジャ', zyu: 'ジュ', zyo: 'ジョ',
    jya: 'ジャ', jyu: 'ジュ', jyo: 'ジョ', cya: 'チャ', cyu: 'チュ', cyo: 'チョ' });

  function romajiToKatakana(text) {
    let out = '';
    let i = 0;
    const s = text;
    while (i < s.length) {
      const ch = s[i];
      const lower = ch.toLowerCase();
      if (!/[a-z']/.test(lower)) {
        // 長音: カナの直後の「-」は「ー」
        out += (ch === '-' && /[゠-ヿ]$/.test(out)) ? 'ー' : ch;
        i += 1;
        continue;
      }
      let matched = false;
      for (let len = 4; len >= 1; len -= 1) {
        const piece = s.substr(i, len).toLowerCase();
        if (piece.length === len && ROMAJI[piece]) {
          out += ROMAJI[piece];
          i += len;
          matched = true;
          break;
        }
      }
      if (matched) continue;
      const next = (s[i + 1] || '').toLowerCase();
      if (lower === 'n' && next && !VOWELS.includes(next) && next !== 'y') {   // 「ん」: n の後ろが子音
        out += 'ン';
        i += 1;
      } else if (next === lower && /[bcdfghjkmpqrstvwxyz]/.test(lower)) {      // 促音: 同じ子音が続く
        out += 'ッ';
        i += 1;
      } else {                                                                 // 打ちかけの子音は残す
        out += lower;
        i += 1;
      }
    }
    return out;
  }

  // --- 全角カタカナ → 半角カタカナ ---------------------------------------------
  const FULL = 'アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホマミムメモヤユヨラリルレロワヲンァィゥェォャュョッー';
  const HALF = 'ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾉﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓﾔﾕﾖﾗﾘﾙﾚﾛﾜｦﾝｧｨｩｪｫｬｭｮｯｰ';
  const TO_HALF = {};
  FULL.split('').forEach((ch, i) => { TO_HALF[ch] = HALF[i]; });
  'ガギグゲゴザジズゼゾダヂヅデドバビブベボ'.split('').forEach((ch) => {
    TO_HALF[ch] = TO_HALF[String.fromCharCode(ch.charCodeAt(0) - 1)] + 'ﾞ';
  });
  'パピプペポ'.split('').forEach((ch) => { TO_HALF[ch] = TO_HALF[String.fromCharCode(ch.charCodeAt(0) - 2)] + 'ﾟ'; });
  TO_HALF['ヴ'] = 'ｳﾞ';
  TO_HALF['　'] = ' ';

  function hiraganaToKatakana(text) {
    return text.replace(/[ぁ-ゖ]/g, (ch) => String.fromCharCode(ch.charCodeAt(0) + 0x60));
  }

  // 何を打っても半角カタカナにそろえる（欄に表示する形）
  function toHalfKana(text) {
    let s = (text || '').replace(/[！-～]/g, (ch) => String.fromCharCode(ch.charCodeAt(0) - 0xfee0));  // 全角英数 → 半角
    s = hiraganaToKatakana(s);
    s = s.normalize('NFKC');              // 半角カタカナ → 全角（濁点も1文字にまとまる）
    s = romajiToKatakana(s);
    return s.replace(/[ァ-ー　]/g, (ch) => TO_HALF[ch] || ch);
  }

  // 照合用の形（全角カタカナ・空白なし・打ちかけの子音は除く）
  function searchKey(text) {
    return toHalfKana(text).normalize('NFKC').replace(/[A-Za-z']+$/, '').replace(/\s+/g, '').toUpperCase();
  }

  window.Kana = { toHalfKana, searchKey, hiraganaToKatakana };
})();
