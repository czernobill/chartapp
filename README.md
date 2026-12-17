# chartapp

Lokale Chart-App für Aktien, Indizes und Krypto, im Stil von TradingView.
Dieses Repository ist das **Python-Backend** (Schichten 0 bis 6 des Entwicklungsplans).
Die Oberfläche ist der OpenCharts-Fork in `D:\programming\OpenCharts` (Schicht 7).

| Quelle | Inhalt |
| --- | --- |
| Yahoo Finance (yfinance) | Aktien, ETFs, Indizes, Wechselkurse; Tageskurse seit IPO; 5/15 min für den aktuellen Handelstag; 1 h bis 730 Tage |
| Binance | Krypto seit Listing, live über WebSocket |

Die Yahoo-Schnittstelle ist inoffiziell und nur für private Nutzung gedacht.

## Einrichten (Windows, Anaconda Prompt)

```
cd /d D:\programming\chartapp
conda env create -f environment.yml
conda activate chartapp
```

Prüfen:

```
pytest                 # alle Tests ohne Internet
pytest -m live         # zusätzlich gegen Yahoo und Binance (Internet nötig)
ruff check src tests
mypy
```

## Benutzen

```
chartapp watchlist add AAPL
chartapp watchlist add ^GDAXI
chartapp watchlist add BTCUSDT
chartapp collect                          # Tageskurse seit IPO laden, später nur Neues
chartapp fetch AAPL --interval 1w --last 5
chartapp chart AAPL SAP.DE ^GSPC --overlay --currency EUR
chartapp indicator AAPL ao --interval 1d
chartapp serve                            # Backend auf http://127.0.0.1:8000
```

Die Datenbank liegt in `%USERPROFILE%\.chartapp\chartapp.duckdb` (änderbar mit `--db` oder der
Umgebungsvariable `CHARTAPP_DB`). Für den täglichen Lauf nach Börsenschluss kann `chartapp collect`
in der Windows-Aufgabenplanung eingetragen werden.

## Oberfläche starten

Zweites Terminal, im OpenCharts-Fork:

```
cd /d D:\programming\OpenCharts
```

Datei `.env.local` mit diesem Inhalt anlegen (wird von Git ignoriert):

```
VITE_ADAPTER=chartapp
```

Dann `npm run dev` und http://localhost:5173 öffnen. Über das Suchfeld der Watchlist findet
das Backend neue Symbole (z. B. „Apple“, „DAX“, „BTC“); ein Klick fügt sie hinzu.

In der Toolbar: `Candles`/`Line` schaltet zwischen Kerzen und Linie, `Log` die logarithmische
Skala, `Div` die Dividendenbereinigung, `EUR` die Umrechnung in Euro und `Compare` legt weitere
Ticker in Prozent über den Chart. Unter `Indicators` hat jeder aktive Indikator Felder für seine
Parameter (SMA und EMA mit bis zu drei Perioden, 0 schaltet eine aus). Zeichnungen und
Einstellungen bleiben nach einem Neuladen erhalten.

Alternativ alles über einen Port: in OpenCharts `npm run build` (mit `VITE_ADAPTER=chartapp` in
`.env.local`), dann `chartapp serve --frontend D:\programming\OpenCharts\dist`.

## Aufbau

| Schicht | Modul | Inhalt |
| --- | --- | --- |
| 1 | `domain.py` | Bar, Instrument, Interval, Series, CorporateAction |
| 2 | `providers/` | YahooProvider, BinanceProvider, BinanceLive, Router |
| 3 | `storage.py`, `collector.py`, `adjust.py`, `gaps.py` | DuckDB, Sammeljob, Bereinigung, Lücken |
| 4 | `indicators.py` | SMA, EMA, MACD, RSI, Slow Stochastic, Awesome Oscillator (auch in Prozent) |
| 5 | `service.py`, `resample.py`, `fx.py`, `overlay.py` | ChartService, Woche/Monat/Jahr, Euro, Overlay |
| 6 | `api.py`, `cli.py` | FastAPI (`/api/...`, WebSocket `/api/live/{symbol}`), Kommandozeile |

API-Dokumentation bei laufendem Server: http://127.0.0.1:8000/docs

## Bewusste Abweichungen vom Plan

- Yahoo liefert Kurse bereits split-bereinigt. Gespeichert wird daher, was Yahoo liefert;
  `split_adjust` greift nur bei Quellen mit Rohkursen. Dividendenbereinigung rechnet das Backend.
- Die Oberfläche berechnet Indikatoren selbst (so ist OpenCharts gebaut). Tests im Fork prüfen
  Slow Stochastic und Awesome Oscillator gegen Referenzwerte dieses Backends.
