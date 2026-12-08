# Seçici: a shopping list ranker that learns your taste

**Seçici** ("selector" in Turkish) is a small neural network that learns how *you* rank products. A browser extension sends the product list you are viewing to a local panel. You rank a few results, and the network learns your preferences, such as brands and price, as well as which results are not the product you searched for at all.

It contains no hard-coded brands, rules or criteria. Everything is learned from your rankings, and all data stays on your computer.

## How it works

```
Product title ──► sentence embedding (384 dims, ONNX) ─┐
Price, rating, review count ───────────────────────────┴─► 387 → 128 → 32 → 2
                                                           ├─ ranking score
                                                           └─ "not the product you searched for" score
```

- **[`beyin.py`](beyin.py)** ("brain"): an open-source sentence embedding model turns each product title into a meaning vector. A small feed-forward network written from scratch in NumPy makes the two predictions.
- **[`secici.py`](secici.py)**: a local HTTP server on `127.0.0.1:8770`. It stores rankings in SQLite, trains the network and serves the panel.
- **[`panel.html`](panel.html)**: the ranking UI, with a live view of the network's size and training progress.
- **[`eklenti/`](eklenti)**: a Chrome extension (Manifest V3) that reads the product list on Google Shopping or Hepsiburada when you click it and sends it to the local panel.

## Privacy

- The panel and API listen only on `127.0.0.1`.
- Requests need a random per-installation token. `eklenti/jeton.js` is generated at startup and is never committed.
- The extension only gets `activeTab` permission and only talks to the local panel.

## Setup

```powershell
python -m venv $HOME\.secici\venv
& $HOME\.secici\venv\Scripts\pip install -r requirements.txt
```

1. Put a 384-dimensional sentence embedding model in ONNX format (`model_quint8_avx2.onnx` plus `tokenizer.json`) in `~/.secici/dil-modeli/`.
2. Run `baslat.bat`, or `python secici.py`.
3. In Chrome, open `chrome://extensions`, enable **Developer mode**, click **Load unpacked** and select the `eklenti` folder.

You can change the data folder with `SECICI_VERI` and the port with `SECICI_PORT`.

The user interface is in Turkish.

## License

[MIT](LICENSE)
