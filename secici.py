"""
SEÇİCİ · Verilen sıralamalardan öğrenen sinir ağı

Kod sadece sayfadaki veriyi taşır. Hangi ürünün daha iyi olduğuna ve ürün olup olmadığına
sinir ağı karar verir. Başlangıçta hiçbir şey bilmez, markaları ve zevki sıralamalardan öğrenir.
Veriler bu bilgisayarda kalır. Panel sadece bu bilgisayardan açılır (127.0.0.1).
"""

import hashlib
import json
import math
import os
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import numpy as np

from beyin import BOYUT, CIKIS, GIRIS, KATMAN, OLCEK, DilModeli, SinirAgi, agi_egit

KOK = Path(__file__).resolve().parent
VERI = Path(os.environ.get("SECICI_VERI") or Path.home() / ".secici")
PORT = int(os.environ.get("SECICI_PORT") or 8770)
LISTE = 10
DEGIL_ESIK = .85
YENILIK = .85                       # Her yeni ders, eskilerin etkisini biraz azaltır; zevk değişebilir.


def sayi(s):
    """Türkçe ve İngilizce sayı yazımını çözer: 12.999,90 / 12,999.90 / 12.999 / 4,6"""
    s = re.sub(r"[^\d.,]", "", str(s or ""))
    if not s:
        return None
    if "." in s and "," in s:
        ond = max(s.rfind("."), s.rfind(","))
        s = re.sub(r"[.,]", "", s[:ond]) + "." + s[ond + 1:]
    elif "," in s or "." in s:
        a = "," if "," in s else "."
        p = s.split(a)
        s = "".join(p) if len(p) > 2 or len(p[-1]) == 3 else p[0] + "." + p[1]
    try:
        return float(s)
    except ValueError:
        return None


def fiyat_coz(s):
    f = sayi(s)
    return f if f and 1 <= f <= 100_000_000 else None


def yorum_coz(s):
    if s is None:
        return 0
    m = re.search(r"([\d.,]+)\s*(b|bin|k|mn|m)?\b", str(s), re.IGNORECASE)
    if not m:
        return 0
    n = sayi(m.group(1)) or 0
    kat = {"b": 1e3, "bin": 1e3, "k": 1e3, "mn": 1e6, "m": 1e6}.get((m.group(2) or "").lower(), 1)
    return int(n * kat)


def puan_coz(s):
    p = sayi(s)
    return p if p is not None and 0 < p <= 5 else None


def urun_anahtari(baslik):
    """Aynı ürünün farklı yazımını veri temizliği için birleştirir."""
    s = re.sub(r"(\d)\s+(?=[a-zçğıöşü])", r"\1", baslik.casefold())
    return " ".join(sorted(re.findall(r"[\wçğıöşü]+", s)))


def birlestir(urunler):
    """Farklı mağazalardaki aynı ürünü tek satır yapar."""
    gruplar = {}
    for u in urunler:
        gruplar.setdefault(urun_anahtari(u["baslik"]), []).append(u)
    sonuc = []
    for g in gruplar.values():
        g.sort(key=lambda u: u["fiyat"])
        a = dict(g[0])
        puanli = [u for u in g if u["puan"] is not None]
        if puanli:
            en = max(puanli, key=lambda u: u["yorum"])
            a["puan"], a["yorum"] = en["puan"], en["yorum"]
        a["link"] = next((u["link"] for u in g if u["link"]), "")
        a["teklif"] = [{"fiyat": u["fiyat"], "magaza": u["magaza"]} for u in g]
        sonuc.append(a)
    return sonuc


def urun_gibi(baslik):
    """Sayfa adresi ve reklam cümlesi ürün kartı verisi değildir."""
    b = baslik.replace("‎", "").strip()
    return len(b) >= 6 and "›" not in b and " · " not in b and not re.match(r"https?://", b, re.IGNORECASE)


def kategori(sorgu):
    return re.sub(r"\s+", " ", str(sorgu or "").casefold()).strip()[:80] or "genel"


def z(d):
    v = [x for x in d if x is not None]
    if len(v) < 2:
        return [0.0] * len(d)
    o = sum(v) / len(v)
    s = math.sqrt(sum((x - o) ** 2 for x in v) / len(v))
    if s < 1e-9:
        return [0.0] * len(d)
    return [0.0 if x is None else max(-3.0, min(3.0, (x - o) / s)) for x in d]


def sayisal(urunler):
    """Fiyat, puan ve yorumu ağın okuyacağı sayılara çevirir. İyi veya kötü diye yorumlamaz."""
    F = z([math.log(u["fiyat"]) for u in urunler])
    P = z([u["puan"] for u in urunler])
    Y = z([math.log1p(u["yorum"]) for u in urunler])
    return [[F[i], P[i], Y[i]] for i in range(len(urunler))]


def uyum(model_sira, gercek_sira):
    """İki sıralamadaki ürün çiftlerinin yüzde kaçı aynı yönde?"""
    yer = {u: i for i, u in enumerate(model_sira)}
    a = [yer[u] for u in gercek_sira if u in yer]
    t = len(a) * (len(a) - 1) / 2
    return sum(a[i] < a[j] for i in range(len(a)) for j in range(i + 1, len(a))) / t if t else 1.0


class Secici:
    def __init__(self):
        VERI.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(VERI / "secici.db", check_same_thread=False)
        self.kilit = threading.RLock()
        self.egit_kilit = threading.Lock()
        with self.kilit:
            self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS liste(id INTEGER PRIMARY KEY, sorgu TEXT, kategori TEXT, zaman INTEGER);
            CREATE TABLE IF NOT EXISTS urun(id INTEGER PRIMARY KEY, liste_id INTEGER, baslik TEXT, fiyat REAL,
                puan REAL, yorum INTEGER, magaza TEXT, link TEXT, ozellik TEXT, x TEXT);
            CREATE INDEX IF NOT EXISTS urun_liste ON urun(liste_id);
            CREATE TABLE IF NOT EXISTS ders(liste_id INTEGER PRIMARY KEY, kategori TEXT, zaman INTEGER,
                sira TEXT, uyum REAL, kor INTEGER);
            CREATE TABLE IF NOT EXISTS gomu(anahtar TEXT PRIMARY KEY, v BLOB);
            """)
            sutun = {r[1] for r in self.db.execute("PRAGMA table_info(urun)")}
            for ad, tur in (("teklif", "TEXT"), ("durum", "TEXT DEFAULT 'liste'"), ("kontrol", "INTEGER DEFAULT 0")):
                if ad not in sutun:
                    self.db.execute(f"ALTER TABLE urun ADD COLUMN {ad} {tur}")
            self.db.commit()
        self.dil = DilModeli()
        self.ag, self.egri, self.sure = None, [], 0.0
        self.bilinen = None
        self.egit()

    def gom(self, basliklar):
        """Ürün adlarını dil modeliyle 384 sayıya çevirir, aynı adı tekrar hesaplamaz."""
        a = [hashlib.sha256(b.encode("utf-8")).hexdigest() for b in basliklar]
        with self.kilit:
            var = {}
            for i in range(0, len(a), 400):
                p = a[i:i + 400]
                var.update({k: v for k, v in self.db.execute(
                    f"SELECT anahtar, v FROM gomu WHERE anahtar IN ({','.join('?' * len(p))})", p)})
        eksik = sorted({k: b for k, b in zip(a, basliklar) if k not in var}.items())
        if eksik:
            V = self.dil.vektor([b for _, b in eksik])
            yeni = [(k, v.tobytes()) for (k, _), v in zip(eksik, V)]
            with self.kilit:
                self.db.executemany("INSERT OR REPLACE INTO gomu VALUES(?,?)", yeni)
                self.db.commit()
            var.update(dict(yeni))
        if not a:
            return np.zeros((0, BOYUT), dtype=np.float32)
        return np.stack([np.frombuffer(var[k], dtype=np.float32) for k in a])

    def girdi(self, basliklar, sayilar):
        E = self.gom(basliklar)
        return np.hstack([E * OLCEK, np.asarray(sayilar, dtype=np.float32).reshape(len(basliklar), 3)]).astype(np.float64)

    def tahmin(self, basliklar, sayilar):
        if self.ag is None or not basliklar:
            return np.zeros(len(basliklar)), np.zeros(len(basliklar))
        return self.ag.tahmin(self.girdi(basliklar, sayilar))

    def egit(self):
        """Bütün dersleri sıfırdan öğrenir. Aynı dersler aynı beyni üretir."""
        with self.egit_kilit:
            with self.kilit:
                dersler = self.db.execute("SELECT sira FROM ders ORDER BY zaman DESC, liste_id DESC LIMIT 300").fetchall()[::-1]
                satir = {i: (b, json.loads(x or "{}")) for i, b, x in self.db.execute(
                    "SELECT id, baslik, x FROM urun WHERE durum='liste'")}
                degil = self.db.execute("SELECT baslik, x FROM urun WHERE durum='degil'").fetchall()
            B, S, ust, alt, Y = [], [], [], [], []
            sira_no, agir = [], []
            for n_ders, (d,) in enumerate(dersler):
                ids = [i for i in json.loads(d) if i in satir and isinstance(satir[i][1], list)]
                yas = len(dersler) - 1 - n_ders
                bas = len(B)
                for n, i in enumerate(ids):
                    B.append(satir[i][0])
                    S.append(satir[i][1])
                    Y.append(0)
                    sira_no.append(n + 1)
                for a in range(len(ids)):
                    for c in range(a + 1, len(ids)):
                        ust.append(bas + a)
                        alt.append(bas + c)
                        agir.append(YENILIK ** yas)
            if not ust:
                with self.kilit:
                    self.ag, self.egri, self.sure, self.bilinen = None, [], 0.0, None
                return
            pozitif = len(B)
            for b, x in degil:
                x = json.loads(x or "[]")
                B.append(b)
                S.append(x if isinstance(x, list) and len(x) == 3 else [0.0, 0.0, 0.0])
                Y.append(1)
            X = self.girdi(B, S)
            Yd = np.asarray(Y, dtype=float)
            di = np.arange(len(B)) if Yd.sum() else None
            ag, egri, sure = agi_egit(X, np.asarray(ust), np.asarray(alt), di, Yd if di is not None else None,
                                      np.asarray(agir, dtype=float))
            with self.kilit:
                self.ag, self.egri, self.sure = ag, egri, sure
                self.bilinen = (X[:pozitif, :BOYUT] / OLCEK, B[:pozitif], sira_no)

    def benzer(self, baslik):
        """Karar sebebi değildir; ağın öğrendiği örneklerden en yakınını gösterir."""
        if not self.bilinen:
            return None
        E, ad, no = self.bilinen
        s = E @ self.gom([baslik])[0]
        i = int(np.argmax(s))
        return {"baslik": ad[i], "sira": no[i], "yakinlik": float(s[i])} if s[i] >= .5 else None

    def yeniden_hesapla(self, lid):
        with self.kilit:
            s = self.db.execute("SELECT id, fiyat, puan, yorum FROM urun WHERE liste_id=? AND durum='liste'", (lid,)).fetchall()
        if not s:
            return
        x = sayisal([{"fiyat": f, "puan": p, "yorum": y or 0} for _, f, p, y in s])
        with self.kilit:
            self.db.executemany("UPDATE urun SET x=?, kontrol=0 WHERE id=?", [(json.dumps(v), r[0]) for v, r in zip(x, s)])
            self.db.commit()

    def urun_isaretle(self, uid, degil):
        with self.kilit:
            r = self.db.execute("SELECT liste_id, durum FROM urun WHERE id=?", (uid,)).fetchone()
            if not r or (degil and r[1] != "liste") or (not degil and r[1] not in ("degil", "oto")):
                return False
            lid = r[0]
            if degil:
                self.db.execute("UPDATE urun SET durum='degil' WHERE id=?", (uid,))
                d = self.db.execute("SELECT sira FROM ders WHERE liste_id=?", (lid,)).fetchone()
                if d:
                    self.db.execute("UPDATE ders SET sira=? WHERE liste_id=?",
                                    (json.dumps([i for i in json.loads(d[0]) if i != uid]), lid))
                y = self.db.execute("SELECT id, baslik, fiyat, puan, yorum FROM urun WHERE liste_id=? AND durum='yedek' ORDER BY id",
                                    (lid,)).fetchall()
                if y:
                    x = sayisal([{"fiyat": f, "puan": p, "yorum": n or 0} for _, _, f, p, n in y])
                    s = self.tahmin([a[1] for a in y], x)[0]
                    self.db.execute("UPDATE urun SET durum='liste' WHERE id=?", (y[int(np.argmax(s))][0],))
            else:
                a = self.db.execute("SELECT id, baslik, x FROM urun WHERE liste_id=? AND durum='liste'", (lid,)).fetchall()
                if len(a) >= LISTE:
                    s = self.tahmin([t[1] for t in a], [json.loads(t[2]) for t in a])[0]
                    self.db.execute("UPDATE urun SET durum='yedek' WHERE id=?", (a[int(np.argmin(s))][0],))
                self.db.execute("UPDATE urun SET durum='liste' WHERE id=?", (uid,))
            self.db.commit()
        self.yeniden_hesapla(lid)
        self.egit()
        return True

    def sayfa_ekle(self, veri):
        gorulen, urunler = set(), []
        for h in (veri.get("urunler") or [])[:80]:
            baslik = re.sub(r"\s+", " ", str(h.get("baslik") or "")).strip()[:220]
            f = fiyat_coz(h.get("fiyat"))
            a = (baslik.casefold(), f)
            if not urun_gibi(baslik) or not f or a in gorulen:
                continue
            gorulen.add(a)
            link = str(h.get("link") or "")[:1500]
            urunler.append({"baslik": baslik, "fiyat": f, "puan": puan_coz(h.get("puan")), "yorum": yorum_coz(h.get("yorum")),
                            "magaza": str(h.get("magaza") or "")[:60],
                            "link": link if link.startswith(("https://", "http://")) else ""})
        urunler = birlestir(urunler)
        if len(urunler) < 3:
            return None
        s, d = self.tahmin([u["baslik"] for u in urunler], sayisal(urunler))
        ayrik = [u for u, p in zip(urunler, d) if p >= DEGIL_ESIK]
        kalan = [(u, float(k)) for u, k, p in zip(urunler, s, d) if p < DEGIL_ESIK]
        if len(kalan) < 3:
            ayrik, kalan = [], [(u, float(k)) for u, k in zip(urunler, s)]
        kalan.sort(key=lambda t: -t[1])         # Eğitilmemiş beyinde bütün puanlar 0, sayfa sırası korunur.
        ilk = [u for u, _ in kalan[:LISTE]]
        yedek = [u for u, _ in kalan[LISTE:]]
        x = sayisal(ilk)
        kayit = [(u, v, "liste") for u, v in zip(ilk, x)] + [(u, [], "yedek") for u in yedek] + [(u, [], "oto") for u in ayrik]
        with self.kilit:
            c = self.db.execute("INSERT INTO liste(sorgu, kategori, zaman) VALUES(?,?,?)",
                                (str(veri.get("sorgu") or "Ürün araması")[:120], kategori(veri.get("sorgu")), int(time.time())))
            lid = c.lastrowid
            self.db.executemany("""INSERT INTO urun(liste_id, baslik, fiyat, puan, yorum, magaza, link, ozellik, x, teklif,
                                   durum, kontrol) VALUES(?,?,?,?,?,?,?,'{}',?,?,?,0)""",
                                [(lid, u["baslik"], u["fiyat"], u["puan"], u["yorum"], u["magaza"], u["link"], json.dumps(v),
                                  json.dumps(u["teklif"], ensure_ascii=False), du) for u, v, du in kayit])
            self.db.commit()
        return lid

    def liste(self, lid):
        with self.kilit:
            l = self.db.execute("SELECT id, sorgu, kategori, zaman FROM liste WHERE id=?", (lid,)).fetchone()
            if not l:
                return None
            satir = self.db.execute("""SELECT id, baslik, fiyat, puan, yorum, magaza, link, x, teklif
                                       FROM urun WHERE liste_id=? AND durum='liste' ORDER BY id""", (lid,)).fetchall()
            ayrik = [{"id": a, "baslik": b, "fiyat": c, "durum": d} for a, b, c, d in self.db.execute(
                "SELECT id, baslik, fiyat, durum FROM urun WHERE liste_id=? AND durum IN ('degil', 'oto')", (lid,))]
            ders = self.db.execute("SELECT 1 FROM ders WHERE liste_id=?", (lid,)).fetchone()
        s = self.tahmin([r[1] for r in satir], [json.loads(r[7]) for r in satir])[0]
        urunler = [{"id": i, "baslik": b, "fiyat": f, "puan": p, "yorum": y, "magaza": m, "link": k,
                    "teklif": json.loads(t) if t else [{"fiyat": f, "magaza": m}], "skor": float(q),
                    "benzer": self.benzer(b)} for (i, b, f, p, y, m, k, _, t), q in zip(satir, s)]
        urunler.sort(key=lambda u: -u["skor"])
        return {"id": l[0], "sorgu": l[1], "kategori": l[2], "zaman": l[3], "ogretildi": bool(ders),
                "urunler": urunler, "ayrik": ayrik}

    def ogret(self, lid, sira, kor):
        with self.kilit:
            if not self.db.execute("SELECT 1 FROM liste WHERE id=?", (lid,)).fetchone():
                return None
            r = self.db.execute("SELECT id, baslik, x FROM urun WHERE liste_id=? AND durum='liste' ORDER BY id", (lid,)).fetchall()
            if sorted(sira) != sorted(a[0] for a in r):
                return None
            eski = self.db.execute("SELECT uyum, kor FROM ders WHERE liste_id=?", (lid,)).fetchone()
            kat = self.db.execute("SELECT kategori FROM liste WHERE id=?", (lid,)).fetchone()[0]
        s = self.tahmin([a[1] for a in r], [json.loads(a[2]) for a in r])[0]
        model = [r[i][0] for i in np.argsort(-s, kind="stable")]
        u = uyum(model, sira)
        if eski:                        # İlk ölçüm korunur: düzeltilmiş liste isabeti şişirmesin.
            u, kor = eski[0], eski[1]
        with self.kilit:
            self.db.execute("INSERT OR REPLACE INTO ders VALUES(?,?,?,?,?,?)",
                            (lid, kat, int(time.time()), json.dumps(sira), u, int(bool(kor))))
            self.db.commit()
        self.egit()
        return {"uyum": u, "kor": bool(kor)}

    def durum(self):
        with self.kilit:
            listeler = [{"id": a, "sorgu": b, "zaman": c, "ogretildi": bool(d)} for a, b, c, d in self.db.execute(
                """SELECT l.id, l.sorgu, l.zaman, r.liste_id FROM liste l LEFT JOIN ders r ON r.liste_id=l.id
                   ORDER BY l.id DESC LIMIT 40""")]
            olcum = [{"sorgu": a, "uyum": b} for a, b in self.db.execute(
                "SELECT l.sorgu, r.uyum FROM ders r JOIN liste l ON l.id=r.liste_id WHERE r.kor=1 ORDER BY r.zaman")]
            ders = self.db.execute("SELECT COUNT(*) FROM ders").fetchone()[0]
            degil = self.db.execute("SELECT COUNT(*) FROM urun WHERE durum='degil'").fetchone()[0]
        return {"listeler": listeler, "olcum": olcum, "ders": ders,
                "beyin": {"katman": [GIRIS, *KATMAN, CIKIS], "dugme": SinirAgi.dugme_sayisi(), "egitildi": self.ag is not None,
                          "egri": self.egri, "sure": round(self.sure, 2), "degil": degil}}


def jeton_al():
    yol = VERI / "jeton"
    VERI.mkdir(parents=True, exist_ok=True)
    if yol.exists():
        return yol.read_text(encoding="ascii").strip()
    j = secrets.token_urlsafe(32)
    yol.write_text(j, encoding="ascii")
    return j


def sunucu_yap(s, jeton):
    izinli = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}

    class Panel(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def yanit(self, kod, govde, tur="application/json; charset=utf-8"):
            if not isinstance(govde, (str, bytes)):
                govde = json.dumps(govde, ensure_ascii=False)
            if isinstance(govde, str):
                govde = govde.encode("utf-8")
            self.send_response(kod)
            self.send_header("Content-Type", tur)
            self.send_header("Content-Length", str(len(govde)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'")
            self.end_headers()
            self.wfile.write(govde)

        def guvenli(self, jeton_gerekli=True):
            if self.headers.get("Host") not in izinli:
                return False
            return not jeton_gerekli or secrets.compare_digest(self.headers.get("X-Secici-Jeton", ""), jeton)

        def do_GET(self):
            u = urlsplit(self.path)
            if u.path == "/" and self.guvenli(False):
                return self.yanit(200, (KOK / "panel.html").read_text(encoding="utf-8").replace("__JETON__", jeton),
                                  "text/html; charset=utf-8")
            if not self.guvenli():
                return self.yanit(403, "{}")
            if u.path == "/api/durum":
                return self.yanit(200, s.durum())
            if u.path == "/api/liste":
                try:
                    l = s.liste(int(parse_qs(u.query).get("id", ["0"])[0]))
                except ValueError:
                    l = None
                return self.yanit(200 if l else 404, l or {})
            self.yanit(404, "{}")

        def do_POST(self):
            if not self.guvenli():
                return self.yanit(403, "{}")
            n = int(self.headers.get("Content-Length") or 0)
            if n > 2 * 1024 * 1024:
                return self.yanit(413, "{}")
            try:
                v = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self.yanit(400, "{}")
            if self.path == "/api/sayfa":
                lid = s.sayfa_ekle(v)
                return self.yanit(200, {"ok": True, "id": lid}) if lid else self.yanit(422, {"ok": False})
            if self.path == "/api/urun":
                try:
                    ok = s.urun_isaretle(int(v.get("id")), bool(v.get("degil")))
                except (TypeError, ValueError):
                    ok = False
                return self.yanit(200 if ok else 400, {"ok": ok})
            if self.path == "/api/ogret":
                try:
                    r = s.ogret(int(v.get("id")), [int(i) for i in v.get("sira", [])], v.get("kor"))
                except (TypeError, ValueError):
                    r = None
                return self.yanit(200 if r else 400, r or {})
            self.yanit(404, "{}")

    class TekSunucu(ThreadingHTTPServer):
        allow_reuse_address = False

        def server_bind(self):
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    return TekSunucu(("127.0.0.1", PORT), Panel)


def main():
    jeton = jeton_al()
    if not os.environ.get("SECICI_VERI"):       # Deneme kopyası eklentinin anahtarını değiştirmesin.
        (KOK / "eklenti" / "jeton.js").write_text(f'const SECICI_JETON = "{jeton}";\n', encoding="utf-8")
    try:
        sunucu = sunucu_yap(Secici(), jeton)
    except OSError:                     # Zaten çalışıyorsa sadece paneli aç.
        webbrowser.open(f"http://127.0.0.1:{PORT}/")
        return
    if "--panel-acma" not in sys.argv:
        threading.Timer(.8, lambda: webbrowser.open(f"http://127.0.0.1:{PORT}/")).start()
    sunucu.serve_forever()


if __name__ == "__main__":
    main()
