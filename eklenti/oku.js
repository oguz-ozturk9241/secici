/* Sadece açık sayfada görünen ürün kartlarını okur. Yeni istek atmaz, sayfada gezinmez, hiçbir şeye tıklamaz. */
(() => {
  const FIYAT = /(?:₺\s*\d[\d.,]*|\d[\d.,]*\s*(?:TL|₺))/i;
  const FIYATLAR = new RegExp(FIYAT.source, "gi");
  const PUAN_ARIA = /(?:5\s*üzerinden\s*(\d[.,]\d))|(?:(\d[.,]\d)\s*(?:\/\s*5|üzerinden|out of|yıldız))/i;
  const YORUM = /\(\s*([\d.,]+\s*(?:B|bin|K|Mn)?)\s*\)|([\d.,]+\s*(?:B|bin|K|Mn)?)\s*(?:yorum|değerlendirme|reviews?)/i;
  const google = /(^|\.)google\./i.test(location.hostname);
  const TAM_FIYAT = /^(?:₺\s*)?\d[\d.,]*\s*(?:TL|₺)$/i;
  // Hepsiburada kartında: "7 x" + taksit, "29.439 TL%3" eski fiyat, en alttaki tam satır güncel fiyat.
  const hbFiyat = (s) => s.filter((x, i) => TAM_FIYAT.test(x) && !/\d\s*[x×]$/i.test(s[i - 1] || "")).pop() || "";
  const GURULTU = /^(?:sepete|sepette|kupon|yarın|bugün|son \d|ücretsiz|kargo|teslimat|indirim|karşılaştır|sponsorlu|reklam|mağaza|satıcı|fiyat|daha fazla|görüntüle|ziyaret|stokta|iade|\d+\s*(?:gün|mağaza))/i;
  const gorunur = (e) => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== "hidden";
  const satirlar = (k) => (k.innerText || "").split("\n").map((s) => s.trim()).filter(Boolean);
  const kartBul = (e) => {
    if (!google && e.closest("article")) return e.closest("article");
    for (let a = e, d = 0; a && a !== document.body && d < 11; a = a.parentElement, d++) {
      const t = a.innerText || "";
      if (t.length > 1000 || (t.match(FIYATLAR) || []).length > 4) return null;
      if (a.querySelector("img") && satirlar(a).some((s) => s.length >= 10 && !FIYAT.test(s) && !GURULTU.test(s))) return a;
    }
    return null;
  };
  const kartlar = new Set();
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (w.nextNode() && kartlar.size < 200) {
    const p = w.currentNode.parentElement;
    if (!p || !FIYAT.test(w.currentNode.nodeValue || "") || !gorunur(p)) continue;
    const k = kartBul(p);
    if (k) kartlar.add(k);
  }
  if (!google) document.querySelectorAll('[data-test-id^="final-price"]').forEach((e) => {
    const k = e.closest("article");
    if (k && gorunur(e)) kartlar.add(k);
  });
  const liste = [...kartlar].filter((k) => ![...kartlar].some((o) => o !== k && k.contains(o)));
  const urunler = liste.slice(0, 80).map((k) => {
    const s = satirlar(k);
    const adaylar = s.filter((x) => x.length >= 10 && !FIYAT.test(x) && !GURULTU.test(x) &&
      !/^\d[.,]\d\b/.test(x) && !x.includes("›") && !/^https?:/i.test(x));
    const basE = google ? null : k.querySelector("h2, h3, [data-test-id*='title'], [class*='title']");
    const basY = (basE?.getAttribute("title") || basE?.innerText || "").trim();
    const baslik = basY.length >= 10 && !FIYAT.test(basY) ? basY : [...adaylar].sort((a, b) => b.length - a.length)[0] || "";
    const diger = s.filter((x) => x !== baslik);          // Ad içindeki 43 veya (2025) fiyat/yorum sanılmasın.
    const metin = diger.join(" ");
    const son = k.querySelector('[data-test-id^="final-price"]')?.textContent.replace(/\s+/g, " ").trim();
    const fiyatYazi = google ? ((diger.find((x) => FIYAT.test(x)) || "").match(FIYAT) || [""])[0] : son || hbFiyat(diger);
    let puan = null;
    for (const e of [k, ...k.querySelectorAll("[aria-label]")]) {
      const m = PUAN_ARIA.exec(e.getAttribute?.("aria-label") || "");
      if (m) { puan = m[1] || m[2]; break; }
    }
    if (!puan) {
      const m = /(?:^|\s)([0-5][.,]\d)(?=\s|\(|$|★)/.exec(metin.replace(FIYATLAR, " "));
      if (m) puan = m[1];
    }
    const y = YORUM.exec(metin.replace(FIYATLAR, " "));
    const fIndex = s.findIndex((x) => FIYAT.test(x));
    const magaza = !google ? "Hepsiburada" : s.slice(fIndex + 1).find((x) => x !== baslik && x.length >= 2 && x.length <= 40 &&
      !FIYAT.test(x) && !GURULTU.test(x) && !/^\d/.test(x) && !YORUM.test(x)) || "";
    const a = k.closest("a[href]") || k.querySelector("a[href]");
    const link = a && /^https?:/i.test(a.href) ? a.href : "";
    return { baslik, fiyat: fiyatYazi, puan, yorum: y ? (y[1] || y[2]) : null, magaza, link };
  }).filter((u) => u.baslik && u.fiyat && !u.baslik.includes(" · "));
  const q = new URLSearchParams(location.search).get("q") ||
    document.querySelector('input[name="q"], textarea[name="q"]')?.value ||
    (!google && document.querySelector("h1")?.innerText.trim()) || "Ürün araması";
  return { sorgu: q, urunler };
})();
