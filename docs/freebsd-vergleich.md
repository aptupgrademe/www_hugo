# Linux-Aufbau und FreeBSD – was davon wie geht, und was nicht

Dieser Text beantwortet eine Frage: **Alles, was in diesem Repository an
Linux-Mechanik steckt – wie würde man das auf FreeBSD bauen, wenn überhaupt?**

Es geht nicht darum, den Blog umzuziehen. Es geht darum, zu verstehen, was an
dem Aufbau Linux-eigen ist und was eine allgemeine Idee war, für die jedes
Betriebssystem eine eigene Antwort hat.

**Entstanden am 30.12.2026** in einer echten FreeBSD-15.2-RELEASE-Maschine
(amd64, ZFS, als KVM-Gast). Alles, was unten als „geprüft" steht, ist dort
wirklich ausgeführt worden – nicht aus der Dokumentation abgeschrieben.

**Berichtigt am 02.01.2027.** Geprüft wurden einzelne Befehle, das pf-Regelwerk
und eine Jail, jeweils von Hand. Das Playbook `bsd.yml` mit seinen Rollen
entstand danach und ist **nie gegen eine echte Maschine gelaufen**, nur Syntax
und ansible-lint sind geprüft. Dazu wurden die Angaben zu Portscans, rkhunter,
`blacklistd` und `synproxy` korrigiert.

---

## Die kurze Antwort

Von den rund 30 Bausteinen dieses Aufbaus haben **etwa zwei Drittel ein
gleichwertiges oder besseres Gegenstück** auf FreeBSD, oft sogar schon im
Basissystem statt als Fremdpaket. Ein knappes Drittel muss **anders gedacht**
werden, weil FreeBSD ein anderes Modell hat. Und ein kleiner Rest – im
Wesentlichen alles, was auf eBPF oder auf SELinux-Typenübergängen aufbaut –
**hat überhaupt kein Gegenstück**.

Der härteste Befund betrifft HTTP/3: `quic_bpf` ist eBPF, und eBPF gibt es auf
FreeBSD nicht. Die nötige nginx-Fassung dagegen schon – dazu das eigene Kapitel
weiter unten.

---

## Vorab: im Container geht das nicht

Ein Container teilt sich den Kernel des Wirts. FreeBSD-Programme brauchen einen
FreeBSD-Kernel, also läuft FreeBSD nicht in einem Linux-Container – auch nicht
in Podman oder Docker, bei keiner Einstellung. **Umgekehrt** geht es: FreeBSD
kann mit dem Linuxulator Linux-Programme in einer Jail ausführen.

Es muss also eine virtuelle Maschine sein. Zum Testen hier hat genau das
gereicht: QEMU mit KVM, das offizielle qcow2-Abbild von FreeBSD, Zugang per
cloud-init. Vom Herunterladen bis zum angemeldeten System waren es keine zehn
Minuten.

---

## Feature gegen Feature – die kurze Liste

Wer nur wissen will, was wem entgegensteht:

| Linux (hier im Einsatz) | FreeBSD | |
|---|---|---|
| `dnf` / `rpm` | `pkg` | = |
| `dnf-automatic` `upgrade_type=security` | `pkg audit` + `periodic security` | **+** |
| `needs-restarting -r` | `freebsd-version -k` gegen `uname -r` | ~ |
| EPEL + nginx.org + gepinnte Signaturschlüssel | **ein** Paketbaum, dazu `poudriere` für Eigenbauten | **+** |
| systemd-Unit | `rc.d`-Skript + `/etc/rc.conf` (`sysrc`) | ~ |
| systemd-Timer | `cron` + `periodic` | ~ |
| `Persistent=true` (Lauf nachholen) | – | ✗ |
| `OnFailure=` (Fehlermail je Unit) | – | ✗ |
| `ProtectKernelModules`, `PrivateTmp`, … | Jail-Schalter (`allow.*`, `mount.devfs`) | ~ |
| `NoNewPrivileges` + Domänenübergänge | – (es gibt keine Domänen) | ✗ |
| `systemd-run --wait` als Fluchtweg aus der SSH-Sandbox | nicht nötig – es gibt keine Sandbox um SSH | **+** |
| `journalctl -u`, journald | `syslogd` + `/var/log` | ~ |
| `logrotate` | `newsyslog` (Basissystem) | **+** |
| `auditd` + `audit-rules` (Extrapaket) | OpenBSM (Basissystem) | **+** |
| SELinux `targeted` policy | Jail (+ `mac_*`-Module, aber **keine fertige Richtlinie**) | ~ |
| SELinux-Kontexte, `restorecon`, `.te`-Module | – (keine Kontexte im Dateisystem) | ✗ / **+** |
| `mac_portacl` als Gegenstück zu „SELinux lässt nginx nur Port 8008 binden" | `mac_portacl` | = |
| Capabilities (`CAP_BPF`, `CAP_NET_ADMIN`) | Capsicum (anderes Modell: Programm sperrt sich selbst ein) | ~ |
| eBPF (`quic_bpf`) | – | ✗ |
| nftables | `pf` | = |
| nft-Set je Adressfamilie | eine pf-Tabelle für beide | **+** |
| Set-Eintrag mit `timeout 1d` | – (Ersatz: `pfctl -T expire` per cron) | ✗ |
| dynamische Sets + `update`-Regel für Portscans | – (`max-src-conn-rate … overload` bremst nur fertige Verbindungen auf offenen Ports) | ✗ |
| `meta skuid` | `user` / `group` in der Regel | = |
| `limit rate … log` (gedrosseltes Protokoll) | – (pflog ist ein Mitschnitt, ungedrosselt) | ✗ |
| nft-Include für die Länderliste | `table <x> persist file "…"` | **+** |
| `ct direction original` gegen gefälschte SYNs | `synproxy state` (nftables kennt `synproxy` ebenfalls) | = |
| fail2ban (Protokoll + regulärer Ausdruck) | `blocklistd`, früher `blacklistd` (Socket, Basissystem) | **+** |
| AIDE | AIDE **0.19.4** (neuer als die hängende 0.19.2) + `mtree` + `100.chksetuid` | **+** |
| rkhunter | **gibt es nicht als Paket** | ✗ |
| msmtp | `dma` (Basissystem) oder msmtp | **+** |
| `psi=1`, Pressure-Anzeige | – | ✗ |
| LVM/mdadm + ext4/xfs | **ZFS** mit Schnappschüssen, Prüfsummen, Boot-Umgebungen | **+** |
| Podman/Quadlet für Dienste | Jails (`bastille`), kein Container-Laufzeitsystem nötig | ~ |
| Ansible `dnf` / `systemd` / `selinux` | `pkgng` / `service` + `sysrc` / – | ~ |
| Python liegt bereit | **liegt nicht** – erster Schritt `raw: pkg install python3` | ✗ |

## Die Gegenüberstellung

Urteile: **=** gleichwertig · **~** anders gelöst, Ziel erreichbar ·
**+** auf FreeBSD besser · **✗** kein Gegenstück

### Pakete und Updates

| Hier (AlmaLinux) | FreeBSD | |
|---|---|---|
| `dnf`, `ansible.builtin.dnf` | `pkg`, `community.general.pkgng` | = |
| `dnf-automatic`, `upgrade_type = security` | `pkg upgrade` aus einem rc-Skript oder cron | ~ |
| Sicherheits-Updates erkennen (`updateinfo`) | `pkg audit` gegen die vuxml-Datenbank | **+** |
| Fremd-Repos liefern kein `updateinfo` (die Lehre vom 20.11.: nginx blieb auf einer verwundbaren Fassung stehen, weil nginx.org keine Metadaten veröffentlicht) | **existiert als Problem nicht.** `pkg audit` bewertet *installierte Pakete* gegen vuxml, nicht die Metadaten einer Paketquelle. Dazu laufen `410.pkg-audit` und `405.pkg-base-audit` jede Nacht aus dem Basissystem. **Geprüft** | **+** |
| `needs-restarting -r` | `pkg check`, Neustart-Bedarf aus `freebsd-version -k` gegen `uname -r` | ~ |
| `exclude: kernel*`, weil die SSH-Sandbox `/usr/lib/modules` ausblendet | entfällt: kein systemd, keine Sandbox um die SSH-Sitzung, und der Kern kommt mit `freebsd-update`, nicht als Paket | **+** |
| schwache Abhängigkeiten (`install_weak_deps: false`) | `pkg` kennt keine schwachen Abhängigkeiten | **+** |
| EPEL für fail2ban | eine Paketquelle für alles | **+** |

### Dienste und Zeitsteuerung

| Hier | FreeBSD | |
|---|---|---|
| systemd-Units | `rc.d`-Skripte, 172 davon ab Werk. **Geprüft:** `service nginx start`, `sysrc nginx_enable=YES` | ~ |
| systemd-Timer mit `Persistent=true` | `cron`, plus `periodic` für täglich/wöchentlich/monatlich. **Nachgeholte Läufe nach einer Auszeit gibt es nicht** – das ist der spürbarste Verlust | ✗ |
| `OnFailure=` (Fehlermail je Unit) | kein Gegenstück. Fehlerbehandlung gehört ins Skript (`trap`, Rückgabewert prüfen, selbst mailen) | ✗ |
| `systemd-run --wait` für Dinge, die in der SSH-Sitzung scheitern | **wird nicht gebraucht**: FreeBSD sperrt SSH-Sitzungen nicht in eigene Namensräume. `sysctl -w` funktioniert direkt | **+** |
| Sandbox-Einstellungen (`ProtectKernelModules`, `PrivateTmp`, `InaccessiblePaths`, `TemporaryFileSystem`) | strukturell durch Jails statt als Liste von Schaltern je Dienst | ~ |
| `NoNewPrivileges` und die Typenübergänge darunter | **kein Gegenstück.** Das ganze Kapitel „NNP blockiert Domänenübergänge" – fünf Wochen MariaDB in `initrc_t`, das eigene Modul für Redis – entfällt, weil es keine Domänen gibt, zwischen die man wechseln könnte | ✗ (entfällt) |
| `%` im crontab-Befehl wird zum Zeilenumbruch | **dieselbe Falle.** BSD-cron verhält sich hier genauso – die Lehre vom 02.12. gilt unverändert | = |
| `ssh` im Skript verschluckt stdin | identisch, das ist ssh, nicht Linux | = |

### Paketfilter

| Hier | FreeBSD | |
|---|---|---|
| nftables, `table inet` für v4+v6 | `pf`. **Geprüft:** das portierte Regelwerk lädt und wird korrekt aufgelöst | = |
| nft-Sets, je eines für v4 und v6 | pf-Tabellen – **eine Tabelle hält beide Familien**, halbiert die Anzahl | **+** |
| `flags timeout; timeout 1d` je Eintrag | **pf-Tabellen kennen keinen Verfall je Eintrag.** Ersatz: ein cron-Lauf mit `pfctl -t <tabelle> -T expire 86400`. **Geprüft**, funktioniert, ist aber ein beweglicher Teil mehr | ~ |
| Portscan-Erkennung aus zwei dynamischen Sets, einer `update`-Regel und einer Ratenbegrenzung | `max-src-conn-rate 30/60, overload <scanban> flush global` – **nur ein Teilersatz.** Gezählt werden ausschließlich Verbindungen mit vollständigem TCP-Handschlag, also auf offenen Ports. Wer geschlossene Ports abklopft, fällt nicht auf. Gegen Verbindungsfluten ist es dafür sehr kurz, und `flush global` wirft die bestehenden Verbindungen des Angreifers gleich mit weg. **Geprüft:** lädt und wird aufgelöst; ausgelöst wurde die Sperre nicht | ~ |
| `meta skuid "nginx"` für den Ausgangsfilter | `user www` – pf filtert auf Benutzer und Gruppe. **Geprüft:** pf löst es zu `user = 80` auf | = |
| Länderliste als eigene include-Datei in derselben Transaktion | `table <ssh_geo> persist file "..."` – pf lädt Tabellen direkt aus Dateien. **Geprüft** | **+** |
| nur die eigene Tabelle ersetzen, nie `flush ruleset` | pf ersetzt mit `pfctl -f` immer das ganze Regelwerk; für Teilbereiche gibt es **Anker** (`anchor`), die man einzeln nachladen kann | ~ |
| XMAS-/NULL-/invalid-Pakete von Hand verwerfen | `scrub in all fragment reassemble` deckt den Großteil ab | **+** |
| Antispoofing-Liste privater Netze von Hand | `antispoof quick for $if` erzeugt die Regeln selbst. **Geprüft:** aus einer Zeile wurden fünf | **+** |
| Logdrosselung `limit rate 2/minute log` | **kein Gegenstück.** pf protokolliert nach `pflog0`, ungedrosselt; gelesen wird mit `tcpdump`. Die Lehre vom 18.11. (Scan-Rauschen fraß das Logbudget) müsste man anders lösen – oder man nimmt die Mitschnittdatei und dreht am `newsyslog`-Eintrag | ✗ |
| `ct direction original` gegen gefälschte SYN-Pakete | pf legt den Zustand ebenfalls beim SYN an, das Problem besteht also auch. **Dafür** hat pf `synproxy state`: der Filter führt den Handschlag selbst zu Ende, gefälschte SYNs kommen gar nicht erst durch. nftables kann das mit `synproxy` ebenfalls, hier ist es nur nicht im Einsatz. *(nicht getestet)* | = |
| Loopback-Wächter (Überwachungsports nur für bestimmte uids) | möglich, aber nur **ohne** `set skip on lo0` – und dann filtert pf das Loopback vollständig mit, was man wollen muss | ~ |

### Zugriffskontrolle – das Gegenstück zu SELinux

Hier wird es grundsätzlich. **FreeBSD hat ein MAC-Rahmenwerk** (geprüft:
`mac_portacl`, `mac_seeotheruids`, `mac_bsdextended` laden anstandslos, insgesamt
16 Module liegen bereit, darunter mit `mac_biba`, `mac_mls` und `mac_lomac`
echte Mehrstufenmodelle). **Was fehlt, ist eine mitgelieferte Zielrichtlinie**:
nichts entspricht der `selinux-policy-targeted`, die jeden Dienst in eine eigene
Domäne sperrt, ohne dass man eine Zeile Richtlinie schreibt.

Das Gegenstück zur Einsperrung eines Dienstes ist auf FreeBSD die **Jail**. Was
das praktisch heißt, zeigt die Messung:

| geprüft in der Jail | Ergebnis |
|---|---|
| sichtbare Prozesse (`ps ax \| wc -l`, mit Kopfzeile) | **5** statt 47 auf dem Wirt |
| `kldload pf` | `Operation not permitted` |
| rohe Sockets (`ping`) | `Operation not permitted` |
| eigenes `securelevel` hochsetzen | geht, **und wirkt nur in der Jail** (−1 → 1) |

Das ist kein Ersatz für SELinux, sondern ein anderes Modell:

- **SELinux** beschreibt, *welche Datei welcher Dienst anfassen darf*, bis auf
  den einzelnen Typ. Ein Dienst sieht das ganze System, darf aber fast nichts.
- Eine **Jail** nimmt dem Dienst das System weg. Er sieht nur noch seinen
  eigenen Baum, seine eigenen Prozesse, sein eigenes Netz.

Für den Zweck „ein übernommener nginx darf keinen Schaden anrichten" ist die
Jail **sogar stärker** – Prozesse anderer Dienste zu verbergen kann SELinux gar
nicht. Für „nginx darf genau diese zwei Verzeichnisse lesen und sonst nichts"
ist SELinux genauer.

Die drei eigenen Richtlinienmodule dieses Repositories im Einzelnen:

| Modul | auf FreeBSD |
|---|---|
| `homelab_nginx_bpf` (CAP_BPF, CAP_PERFMON für `quic_bpf`) | **entfällt, weil es eBPF nicht gibt** – siehe HTTP/3 unten |
| `homelab_nginx_grafana` (nginx darf zu Grafana auf dem Loopback) | in einer Jail eine Frage der Netzkonfiguration, keine Richtlinie |
| `aide_dosfs` (AIDE darf die EFI-Partition lesen) | entfällt, FreeBSD kennt diese Typenprüfung nicht |
| nginx darf nur bestimmte Ports binden (8008 ja, 8081 nein) | **`mac_portacl`** – genau dafür gemacht. Geprüft: lädt |
| `restorecon` nach jedem Anlegen, `-F` setzt den SELinux-Benutzer zurück | entfällt vollständig. ZFS/UFS haben keine Sicherheitskontexte, nur ACLs | **+** |

### Sperren nach Fehlversuchen

| Hier | FreeBSD | |
|---|---|---|
| fail2ban liest Protokolle und rät per regulärem Ausdruck, was ein Fehlversuch war | **`blacklistd` im Basissystem** (seit FreeBSD 15 `blocklistd`; die alten Namen waren in der Testmaschine noch vorhanden). Der Dienst meldet den Fehlversuch selbst über einen Socket – kein Protokoll, kein regulärer Ausdruck, kein Zeitstempel-Problem. **Geprüft:** `blacklistd` und `/etc/blacklistd.conf` liegen im Basissystem, und `sshd -t` nimmt `UseBlacklist yes` an, die Anbindung ist also einkompiliert | **+** |
| die Lehre „fail2ban schneidet den Zeitstempel vor dem Vergleich weg" | **entfällt** – es gibt nichts zu vergleichen | **+** |
| ein Set je Jail, damit die Entsperrung der einen nicht die andere aufhebt | blacklistd verwaltet seine Tabelle selbst; mit fail2ban (gibt es auch als Paket, mit pf-Aktion) bleibt das Problem bestehen | ~ |
| Köderpfade für Scanner (`/.env`, `/wp-login.php`) | das ist nginx-Protokoll plus fail2ban, also nur mit fail2ban – blacklistd kann nur, was ein Dienst ihm meldet | ~ |

### Protokolle, Integrität, Prüfpfad

| Hier | FreeBSD | |
|---|---|---|
| `logrotate` | **`newsyslog` im Basissystem**, 18 Regeln ab Werk. Geprüft | **+** |
| journald, Drop-in statt `journald.conf` | `syslogd`. Kein strukturiertes Journal, keine `journalctl -u` | ~ |
| `auditd` + `audit-rules` als Extrapaket | **OpenBSM im Basissystem**: `auditd`, `/etc/security/audit_control`, `praudit`, `auditreduce`. Geprüft | **+** |
| AIDE (und die Lehre, dass 0.19.2 mit mehreren Arbeitern hängen kann) | AIDE gibt es als Paket; im Basissystem deckt `mtree` den Zweck ab, und `periodic security` prüft nachts von sich aus geänderte setuid-Programme (`100.chksetuid`), Gruppenrechte, Anmeldungen ohne Kennwort, uid-0-Konten. **Geprüft:** 14 solche Prüfungen ab Werk | ~ / **+** |
| rkhunter | kein Paket mehr: Der Port wurde am 31.12.2025 als verwaist entfernt | ✗ |
| CIS-Härtung als eigene Rolle | keine fertige CIS-Vorlage; dafür ist das Basissystem enger voreingestellt, und `periodic security` nimmt einen Teil ab | ~ |

### Überwachung

| Hier | FreeBSD | |
|---|---|---|
| Prometheus, Grafana, Loki, node_exporter | alle als Paket vorhanden | = |
| `psi=1` und die Pressure-Anzeige | **kein Gegenstück.** Pressure Stall Information ist eine Linux-Erfindung. FreeBSD hat andere Kennzahlen (`vm.stats`, ZFS-ARC), aber nicht diese | ✗ |
| node_exporter liest `/proc/1/mountinfo` – und die Lehre, dass `dontaudit` den Fehler versteckte | `/proc` ist auf FreeBSD nicht einmal standardmäßig eingehängt; der exporter nutzt `sysctl`. Das SELinux-Kapitel entfällt | **+** |
| Monit | als Paket vorhanden | = |

### Mail und Zertifikate

| Hier | FreeBSD | |
|---|---|---|
| msmtp als sendmail-Ersatz | msmtp gibt es; im Basissystem liegt **`dma`** (DragonFly Mail Agent) für genau diesen Zweck | **+** |
| die Lehre „msmtp hat aus einer Unit eine andere SELinux-Domäne als aus der Shell" | entfällt | **+** |
| certbot, ACME-Hook-Verzeichnis | certbot und `acme.sh` als Paket, identisches Vorgehen | = |

### Ansible selbst

| Hier | FreeBSD | |
|---|---|---|
| Python liegt auf dem Zielsystem bereit | **liegt nicht.** Geprüft: das offizielle Abbild hat kein Python. Der erste Schritt muss `raw: pkg install -y python3` sein, danach `ansible_python_interpreter: /usr/local/bin/python3.x` | ~ |
| `ansible.builtin.dnf` | `community.general.pkgng` | = |
| `ansible.builtin.systemd` | `ansible.builtin.service` (spricht rc.d) plus `community.general.sysrc` für `/etc/rc.conf` | ~ |
| `ansible.posix.selinux`, `seboolean`, `sefcontext` | ersatzlos – an ihre Stelle treten Jail-Definitionen und `mac_*`-Module | ✗ |
| `ansible.posix.mount` und die Falle mit den gestapelten Einhängungen | FreeBSD stapelt hier nicht, weil SSH-Sitzungen keine eigenen Namensräume bekommen | **+** |
| `force_handlers`, `async`, `when`-Fallen, Prüflauf-Disziplin | alles unverändert – das ist Ansible, nicht das Betriebssystem | = |

---

## Offene Frage: HTTP/3

Das ist der Punkt, an dem die Portierung wehtut.

Die Lehre dieses Repositories lautet: HTTP/3 braucht nginx aus der
Hauptentwicklungslinie **mit `quic_bpf on`**. Ohne das hält ein Arbeitsprozess,
den eine lange Verbindung am Leben hält, nach einem Neuladen weiter die
gemeinsamen UDP-443-Sockets, und etwa eine von acht QUIC-Verbindungen hängt.
Gemessen: 1.26.3 hing 40 von 320 Abrufen, 1.30.6 40 von 1.000, 1.31.8 0 von
2.370.

`quic_bpf` ist, wie der Name sagt, **eBPF**. Und eBPF gibt es auf FreeBSD nicht.

Was gemessen wurde: `pkg install nginx` liefert **nginx 1.30.9, gebaut mit
`--with-http_v3_module`** – HTTP/3 ist also da, ohne Fremdquelle, ohne gepinnte
Signaturschlüssel, ohne die ganze nginx.org-Repository-Mechanik.

**Nachtrag, und er entschärft den Befund deutlich:** der Paketbaum enthält auch
`nginx-devel` in **1.31.11** – also die Hauptentwicklungslinie, und damit eine
Fassung *neuer* als die 1.31.8, die hier 0 von 2.370 Abrufen hängen ließ. Die
Fassung ist auf FreeBSD also zu haben. Was fehlt, ist allein der Schalter.

Und beim genauen Lesen der eigenen Messreihe fällt auf: **1.26.3 hing auch
*mit* `quic_bpf`.** Die Fassung war das Entscheidende. Ob `quic_bpf` auf 1.31
überhaupt noch nötig ist, haben die Messungen von damals nie getrennt geprüft –
es wurde beides zusammen eingeschaltet. Gut möglich, dass FreeBSD mit
`nginx-devel` ohne jeden Schalter sauber neu lädt.

Beweisen lässt sich das nur mit einer Lastmessung über tausende Abrufe mit
offen gehaltenen Verbindungen, genau wie damals – acht saubere Downloads haben
hier schon einmal nichts bewiesen. **Das wäre der erste Versuch auf einem
realen Server.** Weitere Rückfallebenen: `freenginx-devel` (1.31.7, der Fork)
oder `caddy` (2.11.9), das HTTP/3 von Haus aus kann.

---

## Was teurer wird, was billiger

**Billiger auf FreeBSD** – weil im Basissystem statt als Fremdpaket:
Protokollrotation, Prüfpfad, nächtliche Sicherheitsprüfungen, Sperren nach
Fehlversuchen, Mailversand, Verwundbarkeitsprüfung der Pakete. Dazu der
Paketfilter, der Überlasttabellen eingebaut mitbringt,
wo hier Sets, dynamische Zähler und eine update-Regel nötig waren. Und das
ganze SELinux-Kapitel entfällt – mit ihm aber auch seine Genauigkeit.

**Teurer:** Es gibt kein systemd. Nachgeholte Läufe (`Persistent=true`),
Fehlermails je Unit (`OnFailure=`) und die Sandbox-Schalter je Dienst muss man
alle selbst bauen – in Skripten, mit `trap` und Rückgabewertprüfung. Für einen
Aufbau, der acht Timer und eine Fehlermail-Unit hat, ist das die meiste Arbeit
der ganzen Portierung.

**Aufwand, grob:** 26 Rollen, 118 Dateien. Davon hängen 38 an systemd, 24 an
dnf/rpm, 22 an nftables und 12 an SELinux. Der Paketfilter ist an einem
Nachmittag portiert (dieser hier war es). Die Dienste und Zeitsteuerung sind
die eigentliche Arbeit. Ein lauffähiger Blog mit Paketfilter, Jail und
Nachtprüfungen ist ein überschaubares Stück Arbeit; die vollständige Härtung
mit allem, was hier über Monate hineingeflossen ist, ist es nicht.

---

## Reifegrad: realer Server ja, live nein

**Für einen Versuch auf einem realen Testserver reicht der Stand.** Die Befehle
hinter `bsd.yml` – nginx aus dem Paket, pf-Regelwerk, Jail – sind auf einer
FreeBSD-Maschine von Hand gelaufen. Das Playbook selbst noch nie; der erste Lauf
wird also Fehler zeigen. Der nächste sinnvolle Schritt wäre ein gemieteter Server
mit fester Adresse, auf dem der Blog **parallel** aufgebaut wird – unter einem
eigenen Namen, nicht unter dem echten. Dann lässt sich das messen, was hier
offen ist, allen voran HTTP/3 unter Last.

**Live nehmen kann man das nicht.** Nicht, weil etwas kaputt wäre, sondern weil
schlicht die Hälfte fehlt. Konkret:

| fehlt | warum das live blockiert |
|---|---|
| **TLS** | Es gibt keine `bsd`-Rolle für certbot. Ohne Zertifikat kein HTTPS, und die Domäne steht auf der HSTS-Preload-Liste: ein Zertifikatsfehler lässt sich nicht wegklicken, auch nicht von uns |
| **Die Seite selbst** | Keine nginx-Konfiguration: keine Kopfzeilen, keine CSP, keine Weiterleitungen, kein `410 Gone` für die entfernten Schlagwortseiten, keine Suche, keine Besucherzählung. `bsd_base` installiert nginx, mehr nicht |
| **Die Auslieferung** | `blog-deploy` ist auf Linux zugeschnitten; die Releases sind hart verlinkt (`rsync -H`) |
| **Der Webserver in der Jail** | Die Jail ist bewiesen, aber nginx läuft noch **nicht** darin. Dazu käme: eigene Adresse statt `ip4 = inherit`, eigener Dateibaum statt nur-lesendem nullfs vom Wirt |
| **Überwachung** | Kein Prometheus, kein Grafana, kein Loki, kein Monit, kein node_exporter in den Rollen – die Pakete gibt es, die Rollen nicht |
| **Mail** | Kein msmtp/dma eingerichtet. Ohne das kommt keine einzige Fehlermeldung an |
| **Sicherung** | Keine Pull-Sicherung für diesen Host |
| **HTTP/3** | Offen, siehe oben. Das ist eine Messfrage, keine Programmierfrage |
| **Die Nachtjobs** | AIDE, rkhunter (gibt es nicht!), Integritätsprüfung, Update-Bericht – nichts davon ist gebaut |

Grob geschätzt ist das, was hier liegt, **ein Fünftel bis ein Viertel** des
Weges: die Teile, bei denen FreeBSD anders funktioniert und man deshalb etwas
lernt. Der Rest ist Fleißarbeit, bei der FreeBSD sich kaum noch von Linux
unterscheidet.

Und davor steht die Frage, die keine technische ist: ein dritter Dialekt jeder
`common_*`-Rolle will dauerhaft gepflegt werden. Siehe unten.

## Vor- und Nachteile gegenüber der jetzigen Lösung

Die jetzige Lösung ist AlmaLinux 10, nginx aus der Hauptentwicklungslinie von
nginx.org, SELinux im Erzwingen-Modus, nftables, systemd mit Timern und
Sandbox-Schaltern, dnf-automatic, fail2ban aus EPEL, Prometheus/Grafana/Loki.

### Was besser würde

**Weniger Fremdteile.** Protokollrotation, Prüfpfad, nächtliche
Sicherheitsprüfungen, Sperren nach Fehlversuchen, Mailversand und die
Verwundbarkeitsprüfung der Pakete liegen alle im Basissystem. Heute sind das
logrotate, auditd plus `audit-rules`, eine eigene CIS-Rolle, fail2ban aus EPEL,
msmtp und dnf-automatic mit einem selbstgeschriebenen `update-vendor-repos`.

**Eine Paketquelle statt drei.** Heute: AlmaLinux, EPEL und nginx.org – letztere
mit einer lokal abgelegten Schlüsseldatei, deren SHA-256 gepinnt ist, damit dnf
nicht blind importiert, was der Server gerade anbietet. Auf FreeBSD entfällt
diese ganze Mechanik. Und wenn man eine eigene Fassung braucht, baut man sie mit
`poudriere` selbst und hat eine echte eigene Paketquelle statt eines Pins.

**`pkg audit` statt `updateinfo`.** Der Befund, der hier am 20.11.2026 wehgetan
hat – nginx blieb nach einer Sicherheitsfreigabe stehen, weil nginx.org keine
Metadaten veröffentlicht – ist auf FreeBSD gar nicht möglich: geprüft wird das
installierte Paket, nicht die Auskunft der Quelle.

**Der Paketfilter kann mehr von sich aus.** Überlasterkennung, Tabellen aus
Dateien, `user`-Regeln. Weniger selbstgebaute Mechanik heißt weniger
Stellen, an denen die eigene Konstruktion falsch sein kann.

**Das ganze SELinux-Kapitel entfällt.** Keine Domänenübergänge, kein
`restorecon` nach jedem Anlegen, keine eigenen Richtlinienmodule, kein
`dontaudit`, das Fehler versteckt. Das ist der größte einzelne Posten an
Komplexität, den man loswird – man verliert dafür seine Genauigkeit.

**ZFS.** Das ist der Vorteil, den man im Alltag am häufigsten merken würde und
der in keiner Feature-Tabelle auftaucht: ein Schnappschuss vor jedem Deploy und
jedem Update, `zfs rollback` als Rückfallebene, Prüfsummen auf allen Daten, und
mit Boot-Umgebungen (`bectl`) ein Systemupdate, das man zurücknehmen kann. Der
Blog-Server hat heute nichts davon.

### Was schlechter würde

**Kein systemd.** Nachgeholte Läufe (`Persistent=true`), Fehlermails je Unit
(`OnFailure=`) und die Sandbox-Schalter je Dienst müsste man alle in Skripten
nachbauen. Bei acht Timern und einer Fehlermail-Unit ist das die meiste Arbeit
der ganzen Portierung – und selbstgebaut heißt wieder: eigene Fehler.

**Kein strukturiertes Journal.** `journalctl -u <dienst>` fällt weg, und die
Anbindung an Loki liefe über syslog statt über journald.

**Keine fertige Zielrichtlinie.** Die Einsperrung ist nur so fein, wie man
Jails baut. Wer eine Datei-genaue Regel will, bekommt sie nicht.

**Kein `psi=1`.** Die Pressure-Anzeige in Grafana gäbe es nicht mehr.

**rkhunter gibt es nicht als Paket.** Geprüft in der Paketdatenbank von
FreeBSD 15 – `aide` ist da (sogar in 0.19.4, also neuer als die 0.19.2, die
hier einmal 2,5 h hing), `rkhunter` nicht.

**Der dritte Dialekt.** Heute teilen sich dieses Repository und `nextcloud_k3s`
dieselben `common_*`-Rollen; `scripts/compare-roles.sh` zeigt die Abweichungen,
und eine Härtung, die hier gefunden wird, wandert dorthin. Mit FreeBSD gäbe es
eine dritte Fassung jeder Rolle. Das ist das stärkste Argument gegen den Umzug
und hat mit FreeBSD selbst nichts zu tun.

**Das eigene Erfahrungskapital.** Die rund vierzig hart erkämpften Lehren in
`CLAUDE.md` gelten für Linux. Auf FreeBSD fängt man damit bei null an, und die
ersten Monate kosten wieder Fehler – nur andere.

### Was gleich bliebe

Ansible, Hugo, nginx als solches, Prometheus, Grafana, Loki, Alloy, Monit,
certbot, rsync, rdiff-backup. **Alle als Paket vorhanden** (geprüft in der
Paketdatenbank: `grafana` 13.1.1, `grafana-loki3` 3.7.2, `prometheus`,
`node_exporter`, `alloy` 1.16.1, `monit` 6.1.0, `py312-certbot`, `gohugo`,
`rsync` 3.5.2, `py312-rdiff-backup`). Auch Zabbix gäbe es, in 6, 7, 7.4 und 8.

---

## Installieren ohne Ansible

Ansible läuft auf FreeBSD, es braucht nur Python auf dem Ziel. Aber die Frage
ist berechtigt: FreeBSD hat für mehrere Teile dessen, was hier Ansible macht,
eigene Antworten.

### Die Erstinstallation: `bsdinstall` als Skript

Das Gegenstück zu Kickstart oder Preseed heißt **`installerconfig`**. Legt man
eine solche Datei auf das Installationsmedium, läuft die Installation ohne eine
einzige Frage durch – und der Teil hinter `#!/bin/sh` ist ein ganz normales
Shell-Skript im frisch installierten System:

    PARTITIONS=ada0 GPT
    DISTRIBUTIONS="kernel.txz base.txz"

    #!/bin/sh
    sysrc hostname="web"
    sysrc sshd_enable=YES
    sysrc pf_enable=YES
    pkg install -y python3 nginx
    pw useradd -n deploy -m -s /bin/sh

Mehr braucht es nicht. Dass `/etc/rc.conf` eine flache Liste von
Schlüssel-Wert-Paaren ist und `sysrc` sie bearbeitet, macht solche Skripte
kurz – unter systemd wären das Unit-Dateien, Drop-ins und `systemctl enable`.

### Das Abbild: cloud-init

So lief der Versuch hier. FreeBSD veröffentlicht fertige Abbilder mit
cloud-init; Rechnername, Schlüssel und erste Befehle kommen aus `user-data`.
Bei einem gemieteten Server ist das ohnehin der übliche Weg.

### Die Pakete: `poudriere`

Das ist die FreeBSD-Antwort auf „wir brauchen nginx mit anderen Bauoptionen".
`poudriere` baut aus dem Ports-Baum in einer Jail genau die Pakete, die man
will, mit genau den Optionen, die man will, und stellt sie als **eigene
Paketquelle** bereit. Damit entfällt auf einen Schlag: die Fremdquelle
nginx.org, die gepinnte Signaturschlüsseldatei, die Ausnahmeliste für
dnf-automatic und die halbe Pin-Verwaltung in `versions.yml`. Man pinnt nicht
mehr eine fremde Fassung, man baut die eigene.

Der Preis ist ein Baurechner und Bauzeit.

### Die Jails: `bastille`

Für Jails gibt es mit `bastille` ein Werkzeug, das sich ähnlich anfühlt wie
Container: eine `Bastillefile` beschreibt, was in der Jail passiert, Vorlagen
lassen sich wiederverwenden. Für mehrere getrennte Dienste auf einem Rechner
wäre das der Weg – ohne Container-Laufzeitsystem.

### Das Zurücknehmen: `bectl`

Boot-Umgebungen sind das, was unter Linux am meisten fehlt: vor dem Update
`bectl create vor-update`, und wenn es schiefgeht, bootet man die alte Umgebung.
Auf ZFS kostet das nichts.

### Was davon Ansible ersetzt – und was nicht

Nichts davon ersetzt Ansible wirklich. `installerconfig` installiert einmal,
Ansible hält den Zustand. Der Unterschied ist, **wofür** man Ansible noch
braucht: Paketbau, Erstinstallation und Rücknahme übernehmen eigene Werkzeuge,
und `rc.conf` ist so einfach, dass die eigentliche Konfigurationsarbeit
schrumpft. Was bleibt, ist genau das, was Ansible gut kann – und die
Prüflauf-Disziplin bleibt unverändert nötig.

---

## Was in der Testmaschine wirklich lief

FreeBSD 15.2-RELEASE, amd64, ZFS, 2 GB, als KVM-Gast; Zugang per cloud-init.

- `pkg install nginx` → **nginx 1.30.9**, `--with-http_v3_module`,
  `--with-http_v2_module`, `--with-http_ssl_module`
- `service nginx start` + `sysrc nginx_enable=YES` → läuft, liefert aus,
  Arbeitsprozesse unter **`www`** (uid 80)
- das portierte pf-Regelwerk → `pfctl -nf` ohne Fehler, danach geladen und von
  pf korrekt aufgelöst (Tabellen, Überlastregeln, Benutzerfilter)
- `pfctl -t banned -T add/expire` → Verfall von Hand funktioniert
- Jail mit `allow.raw_sockets=0`, `mount.devfs`, nullfs-Wurzel → siehe Messung oben
- `mac_portacl`, `mac_seeotheruids`, `mac_bsdextended` → laden
- `pkg audit -F` → läuft; `410.pkg-audit` und `405.pkg-base-audit` liegen in
  `/usr/local/etc/periodic/security`
- `sshd -t` mit `UseBlacklist yes` → angenommen
- `/etc/periodic/security` → 14 Prüfungen ab Werk
- kein Python im Abbild
- **`pfctl` braucht das geladene pf-Modul schon für die reine Syntaxprüfung**:
  ohne `kldload pf` antwortet es mit „Failed to open netlink"

Die Maschine war eine Wegwerf-VM auf einem Rechner, der tags darauf neu
aufgesetzt wurde, und ist damit verschwunden. Zum Wiederholen: Abbild von
`download.freebsd.org/releases/VM-IMAGES/`, cloud-init-Datenträger mit
`genisoimage -volid cidata`, QEMU mit `-netdev user,hostfwd=tcp::2222-:22`.
Unter Hyper-V geht dasselbe – FreeBSD bringt die Hyper-V-Treiber seit 10.x im
Basissystem mit.
