"""
SEÇİCİ · BEYİN

1. Dil modeli (hazır, açık kaynak): Ürün adını okur, 384 sayılık anlam vektörüne çevirir.
2. Sinir ağı (senin): 387 giriş → 128 nöron → 32 nöron → 2 çıkış.
   Çıkış 1: Bu ürün sıralamada ne kadar yukarıda olmalı?
   Çıkış 2: Bu gerçekten aranan ürün değil mi?

Ağda marka, kriter veya hazır kural yoktur. Her şeyi verilen sıralamalardan öğrenir.
"""

import math
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

DIL = Path.home() / ".secici" / "dil-modeli"
BOYUT = 384
GIRIS = BOYUT + 3
KATMAN = (128, 32)
CIKIS = 2
TUR = 400
HIZ = .002
CURUME = 1e-3
UNUTMA = .15            # Dropout: eğitimde nöronların bir kısmı kapatılır, ezber zorlaşır.
OLCEK = math.sqrt(BOYUT)


class DilModeli:
    def __init__(self):
        o = ort.SessionOptions()
        o.intra_op_num_threads = 2
        o.inter_op_num_threads = 1
        self.oturum = ort.InferenceSession(str(DIL / "model_quint8_avx2.onnx"), o, providers=["CPUExecutionProvider"])
        self.girisler = {g.name for g in self.oturum.get_inputs()}
        self.t = Tokenizer.from_file(str(DIL / "tokenizer.json"))
        self.t.enable_truncation(max_length=128)
        pad = self.t.token_to_id("<pad>")
        self.t.enable_padding(pad_id=1 if pad is None else pad, pad_token="<pad>")

    def vektor(self, metinler):
        if not metinler:
            return np.zeros((0, BOYUT), dtype=np.float32)
        c = []
        for i in range(0, len(metinler), 32):
            e = self.t.encode_batch(metinler[i:i + 32])
            ids = np.array([x.ids for x in e], dtype=np.int64)
            m = np.array([x.attention_mask for x in e], dtype=np.int64)
            g = {"input_ids": ids, "attention_mask": m}
            if "token_type_ids" in self.girisler:
                g["token_type_ids"] = np.zeros_like(ids)
            h = self.oturum.run(None, g)[0]
            a = m[..., None].astype(np.float32)
            v = (h * a).sum(1) / np.clip(a.sum(1), 1, None)
            c.append(v / np.clip(np.linalg.norm(v, axis=1, keepdims=True), 1e-9, None))
        return np.concatenate(c).astype(np.float32)


class SinirAgi:
    def __init__(self, tohum=42):
        self.r = np.random.default_rng(tohum)
        boy = (GIRIS, *KATMAN, CIKIS)
        self.W = [self.r.normal(0, math.sqrt(2 / a), (a, b)) for a, b in zip(boy, boy[1:])]
        self.W[-1] *= .1
        self.B = [np.zeros(b) for b in boy[1:]]

    @staticmethod
    def dugme_sayisi():
        boy = (GIRIS, *KATMAN, CIKIS)
        return sum(a * b + b for a, b in zip(boy, boy[1:]))

    def ileri(self, X, egitim=False):
        h, iz = X, []
        for W, B in zip(self.W[:-1], self.B[:-1]):
            ham = h @ W + B
            aktif = (ham > 0).astype(float)
            maske = (self.r.random(ham.shape) >= UNUTMA) / (1 - UNUTMA) if egitim else np.ones_like(ham)
            iz.append((h, aktif * maske))
            h = ham * aktif * maske
        return h @ self.W[-1] + self.B[-1], h, iz

    def geri(self, G, son, iz):
        """Hatayı son katmandan ilk katmana doğru paylaştırır (geri yayılım)."""
        dW, dB = [None] * len(self.W), [None] * len(self.B)
        dW[-1], dB[-1] = son.T @ G, G.sum(0)
        d = G @ self.W[-1].T
        for k in range(len(iz) - 1, -1, -1):
            giris, m = iz[k]
            d = d * m
            dW[k], dB[k] = giris.T @ d, d.sum(0)
            d = d @ self.W[k].T
        return dW, dB

    def egit(self, X, ust, alt, degil_i=None, degil_y=None, w=None):
        """ust[k] ürünü alt[k] ürününün üstünde olmalı. Bütün düğmeler birlikte ayarlanır."""
        w = np.ones(len(ust)) if w is None else w / w.mean()
        P = self.W + self.B
        m1, m2 = [np.zeros_like(p) for p in P], [np.zeros_like(p) for p in P]
        egri = []
        for t in range(1, TUR + 1):
            c, son, iz = self.ileri(X, True)
            s = c[ust, 0] - c[alt, 0]
            hata = float((np.logaddexp(0, -s) * w).mean())
            g = -w / (1 + np.exp(np.clip(s, -30, 30))) / len(s)
            G = np.zeros_like(c)
            np.add.at(G[:, 0], ust, g)
            np.add.at(G[:, 0], alt, -g)
            if degil_i is not None and len(degil_i):
                o = np.clip(c[degil_i, 1], -30, 30)
                p = 1 / (1 + np.exp(-o))
                a = np.where(degil_y == 1, .5 / max(1, (degil_y == 1).sum()), .5 / max(1, (degil_y == 0).sum()))
                np.add.at(G[:, 1], degil_i, (p - degil_y) * a)
                hata += float((a * -(degil_y * np.log(p + 1e-9) + (1 - degil_y) * np.log(1 - p + 1e-9))).sum())
            dW, dB = self.geri(G, son, iz)
            D = [d + CURUME * w for d, w in zip(dW, self.W)] + dB
            for i, (p, d) in enumerate(zip(P, D)):
                m1[i] = .9 * m1[i] + .1 * d
                m2[i] = .999 * m2[i] + .001 * d * d
                p -= HIZ * (m1[i] / (1 - .9 ** t)) / (np.sqrt(m2[i] / (1 - .999 ** t)) + 1e-8)
            if t == 1 or t % 20 == 0:
                egri.append(round(hata, 4))
        return egri

    def tahmin(self, X):
        c = self.ileri(X)[0]
        return c[:, 0], 1 / (1 + np.exp(-np.clip(c[:, 1], -30, 30)))


def agi_egit(X, ust, alt, degil_i=None, degil_y=None, w=None):
    a = SinirAgi()
    t = time.time()
    egri = a.egit(X, ust, alt, degil_i, degil_y, w)
    return a, egri, time.time() - t
