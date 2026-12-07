# HoYo Code Monitor

[![Release](https://img.shields.io/github/v/release/retvil/hoyo-code-monitor?sort=date)](https://github.com/retvil/hoyo-code-monitor/releases) [![License MIT](https://img.shields.io/badge/license-MIT-green)](../LICENSE) [![Platform Windows](https://img.shields.io/badge/platform-Windows-blue)](https://github.com/retvil/hoyo-code-monitor/releases)

**Ne ratez plus jamais un code promo HoYoverse — surveillance locale et échange auto pour 5 jeux, directement sur votre PC.**

[🇬🇧 English](../README.md) | [🇷🇺 Русский](README.ru.md) | [🇺🇦 Українська](README.uk.md) | [🇰🇿 Қазақша](README.kk.md) | [🇩🇪 Deutsch](README.de.md) | **🇫🇷 Français** | [🇪🇸 Español](README.es.md) | [🇯🇵 日本語](README.ja.md) | [🇵🇱 Polski](README.pl.md) | [🇹🇷 Türkçe](README.tr.md) | [🇨🇳 中文](README.zh.md) | [🇹🇼 繁體中文](README.zh-TW.md)

## De quoi s'agit-il ?

Les jeux HoYoverse publient régulièrement des codes promo à durée limitée — et ils expirent vite. **HoYo Code Monitor** surveille 16 sources de codes dans 5 jeux (Genshin Impact, Honkai: Star Rail, Zenless Zone Zero, Honkai Impact 3rd, Tears of Themis) et échange automatiquement les nouveaux codes sur vos comptes. Tout fonctionne en local sur votre PC : base SQLite, cookies chiffrés, aucune télémétrie, aucun cloud.

### Comment ça marche

1. Le planificateur interroge les sources activées, extrait les codes (`[A-Z0-9]{8,14}`), stocke les nouveaux.
2. Pour chaque compte avec échange auto : `GET webExchangeCdkey` avec les cookies du compte, pause configurable entre les échanges (8 s par défaut).
3. Résultat enregistré : `success` → Done + récompense ; `-2017/-2018` → déjà échangé (compte comme Done) ; `-2001` expiré, `-2003` invalide/Chine uniquement.
4. Les check-ins quotidiens HoYoLAB suivent leur propre planning (04h00 + marge par défaut) : `info → sign → home` par compte × jeu, mêmes cookies, résultats sur la page Check-ins.
5. Si un check-in échoue à cause de cookies expirés, le planificateur peut les **actualiser automatiquement en mode headless** à partir du profil navigateur sauvegardé (option, délai par compte) — sans connexion manuelle tant que la session sauvegardée est valide.
Thème sombre

## Audit de sécurité (v1.6.0)

L'audit v1.6.0 a corrigé 45 problèmes en 4 niveaux de criticité. Principaux changements :

| Domaine | Changement |
|---|---|
| **SSRF** | Les URL de sources résolvant vers des plages privées (10.x, 172.16–31.x, 192.168.x, 127.x, 169.254.x, 0.0.0.0) ou utilisant des schémas non-HTTP sont rejetées |
| **ReDoS** | Les motifs regex avec quantificateurs imbriqués (`(a+)+`, `(.*a)*`) sont rejetés |
| **XSS** | Les noms de sources, valeurs de cookies et chaînes d'erreur rendus dans les endpoints HTML sont échappés avant insertion |
| **CSRF** | Le seed du token est persisté dans un fichier daté ; un seed obsolète est roté au démarrage |
| **Validation jeu** | `POST /import` rejette les payloads avec un champ `game` inconnu |
| **Timeout** | `timeout_seconds` par source est maintenant transmis à aiohttp (ignoré auparavant) |
| **Récompense vide** | Lorsque l'API renvoie aucune donnée, `reward=""` est stocké au lieu de la chaîne `"Redeemed"` |
| **Performance** | Le chemin de stats passe de 20 requêtes SQL à 1 `GROUP BY` ; la liste des codes échangés est triée en SQL |

Les 45 corrections sont couvertes par 30 nouveaux tests de régression.

## Nouveautés en 1.6.x

La rédemption des codes est plus transparente et auto-organisée :

- **Raisons d'échec claires** — lorsqu'un code ne peut pas être rédimé, l'UI
  affiche la cause réelle de l'API plutôt qu'un `error found` obscur. Par ex.
  `code expired or invalid (retcode -2001)` ou `already claimed (retcode -2017)`.
- **Purge automatique des codes morts** — un code qui échoue comme expiré/
  invalide (retcode `-2001`/`-2003`) et qui n'a jamais été rédimé est supprimé
  automatiquement, et les scans ne le réajoutent plus, afin que le même code mort
  ne soit pas retesté à chaque rafraîchissement.
- **Affichage propre de la récompense** — un code rédimé sans détail de
  récompense affiche un marqueur `✓` au lieu d'une cellule vide.

- **Verification immediete** - le bouton "Verifier maintenant" (qui declenchait
  une 500 `****task`) s'execute desormais sur la boucle web et s'acheve. Le detail
  de l'erreur n'est plus masque.

- **Esthétique jeu restaurée** - le passage de v1.6.9 avait trop aplatit
  l'interface. Les couleurs par jeu (turquoise GI, rouge HSR, violet ZZZ,
  ambre HI3, rose ToT), le dégradé hero, la lueur du logo et des cartes sont
  de retour, les gains de qualité restent.

## Fonctionnalités

- **Surveillance en arrière-plan** — vérifie les sources toutes les N minutes (configurable, 15 par défaut)
- **Échange auto** — échange les nouveaux codes via l'API Hoyolab `webExchangeCdkey` (opt-in, par compte)
- **Check-ins quotidiens** — connexion auto sur HoYoLAB pour les 5 jeux : Genshin, Star Rail, ZZZ, HI3, Tears of Themis (opt-in, par compte, planning dédié, idempotent)
- **Multi-sources** — Wiki, Wiki API, API JSON communautaires, sites de guides (16 préréglages)
- **Multi-comptes** — chaque compte a ses cookies chiffrés et son interrupteur
- **Filtre des jeux activés par compte** — chaque compte peut restreindre les check-ins aux jeux choisis (`accounts.games`, migration v15) ; le planificateur passe outre les jeux non activés — plus de lignes « -10002 no-character » inutiles
- **Actualisation auto des cookies** — si un check-in échoue à cause de cookies expirés, ils sont recapturés en mode headless depuis le profil navigateur sauvegardé (option, délai par compte) — la surveillance ne s'interrompt pas sans reconnexion manuelle
- **Statut « actif » par source** — une source interrogée avec succès est marquée « active » ; un échec recentre immédiatement le statut sur « idle » (colonne `last_success`, migration v16)
- **Désactiver la vérification des mises à jour** — `update_check_enabled = false` dans la config désactive complètement l'appel à GitHub, le bandeau n'est plus affiché
- **Statistiques** — total / échangés / échoués, par source, journal d'échange
- **Web UI** — tableau de bord local sur `http://127.0.0.1:8000` en 6 langues
- **Barre système** — icône avec activer/désactiver, menu d'intervalle, réglages en un clic
- **Cookies chiffrés** — Fernet (AES-128), clé dans env / trousseau OS / fichier local
- **Démarrage auto** — démarrage Windows (activé par défaut)

## Captures d'écran

<details>
<summary>Tableau de bord / Sources / Config / Check-ins / Comptes / Auteur</summary>

| Tableau de bord | Sources | Config |
|---|---|---|
| ![Tableau de bord](screenshots/dashboard_fr.png) | ![Sources](screenshots/sources_fr.png) | ![Config](screenshots/config_fr.png) |

| Auteur |
|---|
| ![Auteur](screenshots/author_fr.png) |

| Check-ins | Comptes |
|---|---|
| ![Check-ins](screenshots/checkins_fr.png) | ![Comptes](screenshots/accounts_fr.png) |

</details>

## Sources (vérifiées en direct)

| Source | Type | Statut |
|---|---|---|
| Genshin Wiki (Fandom) | CSS | Peut renvoyer 403 (protection Fandom) |
| Genshin Wiki API | JSON | Fonctionne |
| `hoyo-codes.seria.moe` | JSON API | Fonctionne |
| `api.ennead.cc` (2 points) | JSON API | Fonctionne |
| Pocket Tactics, TheClick, Eurogamer, MMO Culture, Playnforge | Guides CSS | Fonctionnent |

## Builds prêtes

Téléchargez l'installeur depuis [Releases](https://github.com/retvil/hoyo-code-monitor/releases) :

- **Windows** — `hoyo-code-monitor-1.5.2-setup.exe` (installation par utilisateur, sans droits admin)

Installation silencieuse : `setup.exe /S`. Composants : raccourci bureau, démarrage Windows (tous deux activés par défaut).

> **Note :** à la première connexion via navigateur, l'appli télécharge Chromium (~170 Mo, une seule fois).

## Démarrage rapide

```powershell
# 1. Installez et lancez — l'appli vit dans la barre système
# 2. Ajoutez un compte (région : os_usa / os_euro / os_asia / os_cht)
hoyo-code-monitor accounts add main <UID> <REGION>

# 3. Capturez les cookies une fois (le navigateur s'ouvre, connectez-vous une fois)
hoyo-code-monitor accounts login main

# 4. Activez l'échange auto (ou interrupteur par compte dans la Web UI)
hoyo-code-monitor config set redemption_enabled true
```

5. Ouvrez le tableau de bord : `http://127.0.0.1:8000` — Dashboard, Sources, Accounts, Config (sélecteur EN/RU/DE/FR/JA/ZH dans la barre latérale).

## Installation depuis les sources

Python 3.11+ requis ([python.org](https://python.org)).

```powershell
pip install -e .
# Navigateur Playwright pour les sources JS (optionnel)
python -m playwright install chromium
```

Mode barre système (recommandé) / vérification unique / Web UI :

```powershell
hoyo-code-monitor tray
hoyo-code-monitor run-once
python -m uvicorn src.web_ui:app --host 127.0.0.1 --port 8000
```

## FAQ

- **Code en Pending ?** Vérifiez les cookies (ils expirent), `redemption_enabled`, l'interrupteur du compte et l'erreur dans le journal.
- **`-1071 "Please log in"` ?** Relancez `accounts login` — jeu de cookies incomplet.
- **Où sont les données ?** `data/monitor.db`, `config.toml`, `logs/`, `data/.key`. Copiez `data/` pour sauvegarder.

## Auteur & soutien

Voir le bloc « À propos de l'auteur » dans le tableau de bord de l'application, ou ci-dessous :

**Crypto :**

- BTC : `bc1qunld3rsp37qf5gg69aune50y0qqkd0eugg7j97`
- TON : `UQDmvr4SKOxSION3Yky6aOgzAnCDXySPuAbG4EKJa5JUT7tC`
- USDT (TRC20) : `TBPJSSLu1mUcX54g9UyxUohYGf2fuRvbwd`
- USDT (ERC20) : `0x25CAED3776Ef5b18E03392bC5b254Bbd78E8180C`
- USDT (SOL) : `3qgN5z291CEcj2FUi2Zza5DioxKgNw72kC7P52pCcTrG`

## Licence

MIT
