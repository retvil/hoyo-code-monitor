# HoYo Code Monitor

[![Release](https://img.shields.io/github/v/release/retvil/hoyo-code-monitor?sort=date)](https://github.com/retvil/hoyo-code-monitor/releases) [![License MIT](https://img.shields.io/badge/license-MIT-green)](../LICENSE) [![Platform Windows](https://img.shields.io/badge/platform-Windows-blue)](https://github.com/retvil/hoyo-code-monitor/releases)

**Verpassen Sie nie wieder einen HoYoverse-Promocode — lokale Überwachung und Auto-Einlösung für 5 Spiele, direkt auf Ihrem PC.**

[🇬🇧 English](../README.md) | [🇷🇺 Русский](README.ru.md) | [🇺🇦 Українська](README.uk.md) | [🇰🇿 Қазақша](README.kk.md) | **🇩🇪 Deutsch** | [🇫🇷 Français](README.fr.md) | [🇪🇸 Español](README.es.md) | [🇯🇵 日本語](README.ja.md) | [🇵🇱 Polski](README.pl.md) | [🇹🇷 Türkçe](README.tr.md) | [🇨🇳 中文](README.zh.md) | [🇹🇼 繁體中文](README.zh-TW.md)

## Was ist das?

HoYoverse-Spiele veröffentlichen regelmäßig zeitlich begrenzte Promocodes — und sie laufen schnell ab. **HoYo Code Monitor** überwacht 16 Code-Quellen in 5 Spielen (Genshin Impact, Honkai: Star Rail, Zenless Zone Zero, Honkai Impact 3rd, Tears of Themis) und löst neue Codes automatisch auf Ihren Konten ein. Alles läuft lokal auf Ihrem PC: SQLite-Datenbank, verschlüsselte Cookies, keine Telemetrie, keine Cloud.

### So funktioniert es

1. Der Planer fragt aktivierte Quellen ab, extrahiert Codes (`[A-Z0-9]{8,14}`), speichert neue.
2. Für jedes Konto mit aktivierter Auto-Einlösung: `GET webExchangeCdkey` mit Konto-Cookies, konfigurierbare Pause zwischen Einlösungen (Standard 8 s).
3. Ergebnis wird protokolliert: `success` → Done + Belohnung; `-2017/-2018` → bereits eingelöst (zählt als Done); `-2001` abgelaufen, `-2003` ungültig/nur China.
4. Tägliche HoYoLAB-Check-ins laufen nach eigenem Zeitplan (Standard 04:00 + Streuung): `info → sign → home` pro Konto × Spiel, gleiche Cookies, Ergebnis auf der Check-ins-Seite.
5. Falls eine Check-in-Fehlermeldung auf abgelaufene Cookies hinweist, kann der Planer sie **automatisch im Headless-Modus** aus dem gespeicherten Browserprofil aktualisieren (optionale Option, Cooldown pro Konto) – kein manuelles erneutes Anmelden, solange die gespeicherte Sitzung gültig ist.

## Sicherheits-Audit (v1.6.0)

Das v1.6.0-Audit hat 45 Probleme in 4 Schweregraden behoben. Die wichtigsten Änderungen:

| Bereich | Veränderung |
|---|---|
| **SSRF** | Quellen-URLs, die auf private Bereiche (10.x, 172.16–31.x, 192.168.x, 127.x, 169.254.x, 0.0.0.0) auflösen oder nicht-HTTP-Schemata verwenden, werden abgelehnt |
| **ReDoS** | Regex-Muster mit verschachtelten Quantifikatoren (`(a+)+`, `(.*a)*`) werden abgelehnt |
| **XSS** | Quellennamen, Cookie-Werte und Fehlerstrings, die in HTML-Endpunkten gerendert werden, werden vor der Einfügeung escaped |
| **CSRF** | Token-Saat wird in eine datierte Datei persistiert; veraltete Saat wird beim Start rotiert |
| **Spielvalidierung** | `POST /import` lehnt Payloads mit unbekanntem `game`-Feld ab |
| **Timeout** | `timeout_seconds` pro Quelle wird jetzt an aiohttp weitergereicht (zuvor ignoriert) |
| **Leere Belohnung** | Bei fehlenden API-Daten wird `reward=""` statt des Strings `"Redeemed"` gespeichert |
| **Performance** | Stats-Pfad: 20 SQL-Queries → 1 `GROUP BY`; eingelöste Codes-Liste wird in SQL sortiert |

Alle 45 Fixes sind von 30 neuen Regressionstests abgedeckt.

## Neu in 1.6.x

Die Code-Einlösung ist jetzt transparenter und räumt sich selbst auf:

- **Klare Fehlergründe** — wenn ein Code nicht eingelöst werden kann, zeigt die
  UI den tatsächlichen Grund aus der API statt des unklaren `error found`.
  Z. B. `code expired or invalid (retcode -2001)` oder
  `already claimed (retcode -2017)`.
- **Automatisches Bereinigen toter Codes** — ein Code, der als abgelaufen/
  ungültig (Retcode `-2001`/`-2003`) fehlschlägt und nie eingelöst wurde,
  wird automatisch entfernt und von Scans nicht erneut hinzugefügt, damit derselbe
  tote Code nicht bei jedem Aktualisieren erneut getestet wird.
- **Sauberer Belohnungs-Display** — ein eingelöster Code ohne
  Belohnungsdetails zeigt ein `✓`-Symbol statt einer leeren Zelle.

- **Pruefung jetzt** - die Check-in-Taste "Jetzt pruefen" (die eine 500 `****task`
  ausgeloest hatte) laeuft jetzt auf der Web-Loop und schließt ab. Die Fehlerdetails
  werden nicht mehr maskiert.

- **Spiel-Ästhetik wiederhergestellt** - der Redesign-Pass in v1.6.9 hat
  das Interface übermäßig abgeflacht. Die Spiel-Farben (GI-Türkis, HSR-Rot,
  ZZZ-Violett, HI3-Amber, ToT-Pink), der Hero-Verlauf, das Logo-Glow und die
  Spiel-Karten-Glow sind zurück, die Qualitäts-Gewinne bleiben.

## Funktionen

- **Hintergrundüberwachung** — prüft Quellen alle N Minuten (konfigurierbar, Standard 15)
- **Auto-Einlösung** — löst neue Codes über die Hoyolab `webExchangeCdkey` API ein (opt-in, pro Konto)
- **Tägliche Check-ins** — automatische Anmeldung bei HoYoLAB für alle 5 Spiele: Genshin, Star Rail, ZZZ, HI3, Tears of Themis (opt-in, pro Konto, eigener Zeitplan, idempotent)
- **Multi-Source** — Wiki, Wiki-API, Community-JSON-APIs, Guide-Seiten (16 Presets)
- **Multi-Account** — jedes Konto hat eigene verschlüsselte Cookies und eigenen Schalter
- **Filter für aktivierte Spiele** — je Konto kann festgelegt werden, in welchen Spielen Check-ins laufen sollen (`accounts.games`, Migration v15); der Scheduler überspringt nicht aktivierte Spiele — kein unnötiges „-10002 no-character" im Log
- **Automatische Cookie-Aktualisierung** — wenn eine Check-in an abgelaufenen Cookies scheitert, werden sie im Headless-Modus aus dem gespeicherten Browserprofil neu erfasst (optional, Cooldown pro Konto), sodass der Betrieb ohne manuelles erneutes Anmelden läuft
- **„Aktiv"-Status bei Quellen** — erfolgreich abgefragte Quellen werden als „aktiv" angezeigt; bei Fehlschlag wird der Status sofort auf „idle" zurückgesetzt (Spalte `last_success`, Migration v16)
- **Update-Prüfung abschaltbar** — `update_check_enabled = false` in der config deaktiviert den GitHub-Abfrage komplett; das Banner wird nicht angezeigt
- **Statistik** — gesamt / eingelöst / fehlgeschlagen, pro Quelle, Einlöseprotokoll
- **Web UI** — lokales Dashboard unter `http://127.0.0.1:8000` in 6 Sprachen
- **System Tray** — Symbol mit Ein/Aus, Scanintervall-Menü, Einstellungen per Klick
- **Verschlüsselte Cookies** — Fernet (AES-128), Schlüssel in env / OS-Keyring / lokaler Datei
- **Dunkelmodus** — Light/Dark-Schalter in der Sidebar; die Auswahl wird im Browser gespeichert
- **Autostart** — Windows-Login-Autostart (standardmäßig an)

## Screenshots

<details>
<summary>Dashboard / Quellen / Config / Check-ins / Konten / Autor</summary>

| Dashboard | Quellen | Config |
|---|---|---|
| ![Dashboard](screenshots/dashboard_de.png) | ![Quellen](screenshots/sources_de.png) | ![Config](screenshots/config_de.png) |

| Autor |
|---|
| ![Autor](screenshots/author_de.png) |

| Check-ins | Konten |
|---|---|
| ![Check-ins](screenshots/checkins_de.png) | ![Konten](screenshots/accounts_de.png) |

</details>

## Quellen (live geprüft)

| Quelle | Typ | Status |
|---|---|---|
| Genshin Wiki (Fandom) | CSS | Kann 403 liefern (Fandom-Schutz) |
| Genshin Wiki API | JSON | Funktioniert |
| `hoyo-codes.seria.moe` | JSON API | Funktioniert |
| `api.ennead.cc` (2 Endpunkte) | JSON API | Funktioniert |
| Pocket Tactics, TheClick, Eurogamer, MMO Culture, Playnforge | CSS-Guides | Funktionieren |

## Fertige Builds

Installer aus [Releases](https://github.com/retvil/hoyo-code-monitor/releases) herunterladen:

- **Windows** — `hoyo-code-monitor-1.5.2-setup.exe` (Installation pro Benutzer, keine Adminrechte nötig)

Stille Installation: `setup.exe /S`. Komponenten: Desktop-Verknüpfung, Windows-Autostart (beide standardmäßig an).

> **Hinweis:** Beim ersten Browser-Login lädt die App Chromium herunter (~170MB, einmalig).

## Schnellstart

```powershell
# 1. Installieren und starten — die App lebt im System-Tray
# 2. Konto hinzufügen (Region: os_usa / os_euro / os_asia / os_cht)
hoyo-code-monitor accounts add main <UID> <REGION>

# 3. Cookies einmal erfassen (Browser öffnet sich, einmal einloggen)
hoyo-code-monitor accounts login main

# 4. Auto-Einlösung aktivieren (oder Schalter pro Konto in der Web UI)
hoyo-code-monitor config set redemption_enabled true
```

5. Dashboard öffnen: `http://127.0.0.1:8000` — Dashboard, Sources, Accounts, Config (Sprachumschalter EN/RU/DE/FR/JA/ZH in der Seitenleiste).

## Installation aus Quellen

Python 3.11+ erforderlich ([python.org](https://python.org)).

```powershell
pip install -e .
# Playwright-Browser für JS-Quellen (optional)
python -m playwright install chromium
```

Tray-Modus (empfohlen) / Einzelprüfung / Web UI:

```powershell
hoyo-code-monitor tray
hoyo-code-monitor run-once
python -m uvicorn src.web_ui:app --host 127.0.0.1 --port 8000
```

## FAQ

- **Code bleibt Pending?** Cookies prüfen (laufen ab), `redemption_enabled`, Kontoschalter und Fehler im Einlöseprotokoll.
- **`-1071 "Please log in"`?** `accounts login` wiederholen — Cookie-Satz unvollständig.
- **Wo sind die Daten?** `data/monitor.db`, `config.toml`, `logs/`, `data/.key`. Für Backup `data/` kopieren.

## Autor & Unterstützung

Siehe den Block „Über den Autor" im Dashboard der App oder unten:

**Krypto:**

- BTC: `bc1qunld3rsp37qf5gg69aune50y0qqkd0eugg7j97`
- TON: `UQDmvr4SKOxSION3Yky6aOgzAnCDXySPuAbG4EKJa5JUT7tC`
- USDT (TRC20): `TBPJSSLu1mUcX54g9UyxUohYGf2fuRvbwd`
- USDT (ERC20): `0x25CAED3776Ef5b18E03392bC5b254Bbd78E8180C`
- USDT (SOL): `3qgN5z291CEcj2FUi2Zza5DioxKgNw72kC7P52pCcTrG`

## Lizenz

MIT
