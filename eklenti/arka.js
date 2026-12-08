importScripts("jeton.js");

const PANEL = "http://127.0.0.1:8770/";

function rozet(tabId, yazi, renk) {
  chrome.action.setBadgeBackgroundColor({ tabId, color: renk });
  chrome.action.setBadgeText({ tabId, text: yazi });
  chrome.action.setTitle({ tabId, title: "Seçici: " + (yazi === "OK" ? "aktarıldı" : hataAciklama[yazi] || yazi) });
}

const hataAciklama = {
  GOOG: "Google Alışveriş veya Hepsiburada arama sonuçlarını aç",
  YOK: "En az 3 ürün bulunamadı. Google'da Alışveriş sekmesini aç ve sayfayı biraz kaydır",
  KAPA: "Seçici programı çalışmıyor, baslat.bat dosyasını aç",
};

function googleSayfasi(adres) {
  try {
    const u = new URL(adres);
    if (u.protocol !== "https:") return false;
    if (u.hostname === "www.hepsiburada.com") return u.pathname === "/ara" || /-c-\d+\/?$/.test(u.pathname);
    return /^(www\.|shopping\.)?google\.[a-z.]{2,8}$/i.test(u.hostname) &&
      (u.pathname === "/search" || u.pathname.startsWith("/shopping"));
  } catch {
    return false;
  }
}

chrome.action.onClicked.addListener(async (tab) => {
  if (!tab.id || !googleSayfasi(tab.url || "")) return rozet(tab.id, "GOOG", "#a8441f");
  rozet(tab.id, "...", "#176b5b");
  try {
    const [s] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["oku.js"] });
    const veri = s && s.result;
    if (!veri || !veri.urunler || veri.urunler.length < 3) return rozet(tab.id, "YOK", "#a8441f");
    let r;
    try {
      r = await fetch(PANEL + "api/sayfa", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Secici-Jeton": SECICI_JETON },
        body: JSON.stringify(veri),
      });
    } catch {
      return rozet(tab.id, "KAPA", "#a8441f");
    }
    if (!r.ok) return rozet(tab.id, "YOK", "#a8441f");
    const j = await r.json();
    rozet(tab.id, "OK", "#176b5b");
    chrome.tabs.create({ url: PANEL + "#liste=" + j.id });
  } catch {
    rozet(tab.id, "YOK", "#a8441f");
  }
});
