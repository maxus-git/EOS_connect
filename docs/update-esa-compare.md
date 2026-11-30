# EOS Connect ESA Compare in Home Assistant aktualisieren

So kommt eine neue Version (z. B. nach einem Upstream-Merge) vom Entwicklungsrechner in
das laufende Home-Assistant-Add-on **EOS Connect ESA Compare**
(Slug `eos_connect_esa_compare`, Port `18081`).

**Wie das Add-on gebaut wird:** Es ist ein lokales Add-on. Home Assistant baut das Image
selbst aus dem Ordner unter `/addons/`, also aus `Dockerfile`, `config.yaml` und `src/`.
Der Ordner ist ein Git-Klon von `github.com/maxus-git/EOS_connect` und wird über das
VS-Code-Add-on (Studio Code Server) gepullt. Ein Update besteht daher aus drei Schritten:
**pushen, in HA pullen, Add-on neu bauen.**

Konfiguration und Datenbank liegen im Add-on unter `/data`. Dieser Ordner bleibt beim
Update und beim Rebuild erhalten.

---

## 1. Vorbereitung am Entwicklungsrechner

1. Versionsnummer in `config.yaml` erhöhen, z. B. `version: "0.3.42-esa.1"`.
   Home Assistant bietet nur dann ein Update an, wenn sich `version` geändert hat.
2. Tests laufen lassen: `.venv/Scripts/python.exe -m pytest`
3. Branch pushen:

   ```bash
   git push origin esa/industrial-load-forecast
   ```

## 2. Sicherung in Home Assistant

1. **Konfiguration exportieren:** EOS-Connect-UI öffnen (`http://HOME_ASSISTANT:18081`),
   in den Einstellungen das Backup herunterladen.
2. **Add-on sichern:** *Einstellungen → System → Backups → Backup erstellen →
   Teil-Backup →* nur **EOS Connect ESA Compare** auswählen.
   Darüber lässt sich die alte Version samt `/data` wiederherstellen.

## 3. Code in Home Assistant pullen

1. Das Add-on **Studio Code Server** öffnen.
2. Den Add-on-Ordner unter `/addons/…` öffnen und prüfen, dass der Branch
   **`esa/industrial-load-forecast`** ausgecheckt ist (Statusleiste unten links).
3. *Source Control → … → Pull* ausführen. Alternativ im Terminal:

   ```bash
   cd /addons/<ordner-des-addons>
   git status        # muss sauber sein, keine lokalen Änderungen
   git pull
   git log --oneline -3
   ```

   Ganz oben muss der neue Commit stehen, z. B. `fix(config.yaml): Bump version to 0.3.42`.

> Falls `git status` lokale Änderungen meldet: erst klären, woher sie kommen. In HA
> sollte nichts direkt bearbeitet werden. Im Zweifel mit `git stash` beiseitelegen.

## 4. Add-on aktualisieren

1. *Einstellungen → Add-ons → Add-on-Store* öffnen, oben rechts **⋮ → Nach Updates suchen**.
2. Das Add-on **EOS Connect ESA Compare** öffnen. Es zeigt jetzt die neue Version an.
   **Aktualisieren** klicken. Home Assistant baut das Image dann aus dem gepullten Code
   neu. Das dauert einige Minuten, weil `requirements.txt` installiert wird.
3. Falls kein Update angezeigt wird, weil die Version gleich geblieben ist:
   **⋮ → Neu bauen (Rebuild)**.
4. Das Add-on starten bzw. neu starten. `boot: manual` ist gesetzt, deshalb startet
   es nicht automatisch.

## 5. Nach dem Update prüfen

- **Protokoll** des Add-ons: Es dürfen keine Tracebacks beim Start auftauchen. Ab 0.3.40
  läuft die Konfigurations-Migration automatisch.
- **Web-UI** (`:18081`): Die Seite erscheint jetzt schon während des Starts mit einem
  Boot-Overlay. Fällt ein Interface aus, beendet sich der Prozess nicht mehr, sondern
  die UI zeigt den Fehler an. Das Banner beachten.
- **Einstellungen kontrollieren**, vor allem *Load* (`forecast_mode`, z. B.
  `recent_blend`), *Data Source* und *MQTT*. Seit 0.3.41 fragt die UI zuerst die
  Datenquelle ab, bevor sie die EVCC-Felder zeigt.
- **Warnungen** wie *„Additional Load is not placed by this optimizer“* sind neu und
  rein informativ.
- **MQTT:** `eos_connect/status` muss `online` sein, und die retained Steuerwerte unter
  `eos_connect/control/#` müssen aktualisiert werden.
- **Smart Dog NEU** (Node-RED): Die Werte müssen weiter plausibel ankommen. Siehe
  Prüfschritte in `docs/industrial-load-forecast.md`.

## 6. Rollback

1. Add-on stoppen.
2. *Einstellungen → System → Backups* öffnen und das Teil-Backup aus Schritt 2
   wiederherstellen. Damit kommen Image und `/data` zurück.
3. Den Git-Stand im HA-Klon auf den vorherigen Commit setzen, damit ein späteres
   Rebuild nicht wieder die neue Version baut:

   ```bash
   cd /addons/<ordner-des-addons>
   git log --oneline -5
   git checkout <alter-commit>
   ```

   Danach den Fehler am Entwicklungsrechner beheben und neu pushen. Erst dann im
   HA-Klon wieder auf den Branch wechseln: `git checkout esa/industrial-load-forecast && git pull`.
