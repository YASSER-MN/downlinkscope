# Notice d'utilisation de DownlinkScope

DownlinkScope mesure les réponses qui n'arrivent pas à temps à une passerelle
LoRaWAN. Il lit le trafic UDP entre la passerelle et le serveur (protocole
Semtech, port 1700). Il est passif : il n'envoie aucun paquet et ne déchiffre
aucune donnée.

## 1. Installer

Sur Debian 13 ou Ubuntu 24.04 :

```sh
sudo apt install build-essential pkg-config libpcap-dev
make
```

Le programme est `build/downlinkscope`. Il n'a pas besoin d'installation.
`make test` lance les tests, sans droits d'administrateur. Les tests ont aussi besoin de `python3` et de `jq`.

## 2. Premier essai, sans réseau

Le dépôt contient des captures du banc d'essai. Cette commande analyse dix
messages, avec un délai de 380 ms dans chaque sens :

```sh
build/downlinkscope -r tests/golden/smoke-d380.pcap -s
```

Le début du résultat :

```
Uplinks: 10, confirmed: 10, open at the end: 0

Confirmed uplinks (R = 1 s, m = 42.500 ms)
  RX1                          0    0.0 %
  RX2                         10  100.0 %
  LOST                         0    0.0 %
  NO_ORDER                     0    0.0 %
```

Aucun ordre n'est arrivé à temps pour RX1, et les dix ordres pour RX2 sont arrivés à temps.
`open at the end` compte les messages dont la deuxième fenêtre n'était pas terminée à la fin de la
capture. Ils ne comptent pas dans les taux.

## 3. Capturer en direct

La capture a besoin d'un droit. Deux possibilités :

```sh
sudo build/downlinkscope -i eth0 -s                  # une seule fois
sudo setcap cap_net_raw+ep build/downlinkscope       # de façon permanente, sans sudo ensuite
```

- Remplacez `eth0` par le nom de l'interface (`ip link` donne la liste).
- Arrêtez avec Ctrl-C. Le programme lit d'abord les derniers paquets, puis écrit
  le résultat. Il fait de même si la session SSH se ferme.
- Le programme abandonne ses droits spéciaux dès que la capture est ouverte, avec `sudo` et après `setcap`.
  Avec `sudo`, les fichiers de `-o` et de `-w` appartiennent donc à l'utilisateur qui a tapé la commande, et ils doivent
  être dans un dossier où cet utilisateur peut écrire.
- Ajoutez `-w capture.pcap` pour garder les paquets. L'analyse de ce fichier avec
  l'option `-r` donne le même résultat.

**Où capturer ?** Du côté de la passerelle. L'instant de capture est alors celui où la passerelle envoie
ou reçoit le paquet, et la marge est exacte. Une capture du côté du serveur donne une marge trop
grande d'un aller-retour.

**Quelle interface ?** Celle qui mène au serveur, si le pont (ChirpStack Gateway Bridge) est du côté du serveur. Si le pont est
sur la passerelle, ce trafic ne sort pas de la passerelle : capturez sur l'interface `lo`.

**Quel trafic ?** Les taux portent sur les messages confirmés, ceux qui demandent une réponse. Il en faut au moins 50 pour un taux utile.

Si vous ne pouvez pas installer l'outil sur la passerelle, `tcpdump` suffit. Analysez ensuite le
fichier sur votre ordinateur :

```sh
tcpdump -i eth0 -w capture.pcap udp port 1700        # sur la passerelle
build/downlinkscope -r capture.pcap -s               # sur votre ordinateur
```

## 4. Options

| Option | Effet |
|---|---|
| `-r FICHIER` | lire un fichier de capture (pcap ou pcapng) |
| `-i NOM` | capturer sur une interface |
| `-w FICHIER` | avec `-i` : enregistrer les paquets capturés |
| `-v` | écrire une ligne pour chaque paquet décodé |
| `-s` | écrire les indicateurs à la fin |
| `-d` | écrire l'aller-retour de la liaison et le temps du serveur, pour chaque passerelle |
| `-a` | écrire une ligne pour chaque alarme : ancienne trame rejouée, rafale de demandes d'adhésion, temps d'émission trop long |
| `-o FICHIER` | écrire un fichier CSV, une ligne pour chaque message montant |
| `-R SECONDES` | délai RX1, un nombre entier de 1 à 15 (défaut : 1), le même pour tous les capteurs |
| `-m MS` | avance dont la passerelle a besoin avant une émission, avec un point décimal (défaut : `-m 42.5`) |

Il faut exactement une source, `-r` ou `-i`. Les autres options se combinent.

## 5. Lire le résultat

### États d'un message

| État | Signification |
|---|---|
| `RX1` | la passerelle a accepté l'ordre pour la première fenêtre |
| `RX2` | elle a accepté l'ordre pour la deuxième fenêtre |
| `LOST` | au moins un ordre est arrivé, et la passerelle n'en a accepté aucun |
| `NO_ORDER` | aucun ordre du serveur n'est arrivé à la passerelle |
| `COPY` | une autre passerelle a reçu le même message, et sa ligne donne l'état |

Un **ordre** est le paquet du serveur qui demande à la passerelle d'émettre une réponse.
« Accepté » signifie que l'ordre est dans la file d'attente de la passerelle. Si la radio
émet encore un autre message à l'instant prévu, la passerelle abandonne l'ordre sans le
dire au serveur. L'outil calcule ce cas : `Accepted orders with a busy radio`.

### Marge

L'avance d'un ordre est le temps entre son arrivée à la passerelle et l'instant d'émission. La
marge est cette avance moins `m`, l'avance dont la passerelle a besoin (section 6). Au-dessus de 0,
l'ordre arrive à temps. L'option `-s` donne la distribution de la marge, et l'option `-o` sa valeur pour chaque message.

### Aller-retour et temps du serveur

L'option `-d` sépare l'aller-retour de la liaison (`Round trip`) et le temps du serveur
(`Server`). La dernière ligne donne le plus long aller-retour qui permet encore RX1, puis RX2 :

```
Gateway d15c000000000001: 10 uplinks, 10 with a round trip, 10 with an order
                           min        5 %       50 %       95 %        max
  Round trip in ms     761.008    761.008    762.316    762.472    762.472
  Server in ms         331.227    331.227    339.095    342.526    342.526
  RX1 in time up to a round trip of 618.405 ms, RX2 up to 809.202 ms
```

Ici, l'aller-retour dure 762 ms : il est trop long pour RX1, et assez court pour RX2. Ces deux limites
sont des allers-retours : elles sont deux fois plus grandes que les limites du tableau de la section 6,
qui sont celles d'un seul sens. La limite de RX2 est valable si le pont envoie le deuxième ordre
seulement après un refus, comme ChirpStack par défaut.

Le pont doit être du côté du serveur. S'il est sur la passerelle, le `PUSH_ACK` ne traverse pas la
liaison : l'aller-retour paraît presque nul, et les deux limites ne sont pas valables.

Si plusieurs passerelles reçoivent les messages, l'option `-d` compte aussi les réponses perdues qui
seraient arrivées à temps par une autre passerelle. Avec une capture pour chaque passerelle,
`mergecap` les réunit. Leurs horloges doivent être synchronisées à une milliseconde près.

### Réponses réellement émises

Une passerelle envoie un rapport toutes les 30 secondes, avec le nombre de messages qu'elle a émis
(`txnb`). S'il y en a deux ou plus, l'option `-s` ajoute un tableau : les réponses acceptées, les réponses
émises, et la différence. Une différence positive montre des réponses que le serveur croit parties, et
que l'antenne n'a jamais émises.

### Alarmes

L'option `-a` écrit une ligne pour chaque signe qui demande l'attention de l'exploitant. Avec `-v`, la ligne
vient juste après celle du paquet. Les lignes `TX_TIME` viennent à la fin.

```
 106.750000 ALARM REPLAY gw=d15c000000000002 addr=00d15001 fcnt=4 first=41.200000 newest=9
 212.000000 ALARM JOIN_BURST gw=d15c000000000002 joins=10 window=10s
3600.107000 ALARM TX_TIME gw=d15c000000000002 band=869.4-869.65 used=360.382s limit=360s
```

Le protocole Semtech UDP ne vérifie pas l'identité de la passerelle. Tout programme qui atteint le port
UDP du serveur peut donc lui envoyer une trame déjà capturée, ou beaucoup de demandes d'adhésion.
Les deux premières alarmes montrent ces cas.

| Alarme | Signification | Que faire |
|---|---|---|
| `REPLAY` | une trame ancienne du capteur `addr` est revenue, après une trame plus récente. `first` est l'heure de sa première arrivée | comparer l'adresse IP de la source (`-v`) avec celle de la passerelle, et limiter l'accès au port UDP 1700 |
| `JOIN_BURST` | dix demandes d'adhésion (`JOIN_REQUEST`) en moins de 10 s par la même passerelle | chercher une coupure de courant récente. Sinon, vérifier la source comme pour `REPLAY` |
| `TX_TIME` | en une heure, la passerelle a émis plus longtemps que la limite légale de la bande : 1 % ou 10 % du temps | réduire le nombre de messages confirmés, ou le facteur d'étalement (SF) des réponses |

Une alarme n'est pas toujours une attaque :

- Un capteur sans réponse répète sa trame la plus récente. C'est normal, et l'outil n'écrit rien.
- Après une coupure de courant, beaucoup de capteurs demandent l'adhésion en même temps.
- Si les liaisons de deux passerelles ont des délais très différents, une copie en retard peut donner un
  faux `REPLAY`.
- La loi permet un temps plus long à une passerelle qui écoute avant d'émettre (LBT). La capture ne le montre pas.

Avec `-s`, les dernières lignes donnent le nombre d'alarmes et le plus long temps d'émission en une heure,
pour chaque bande :

```
Alarms: REPLAY 1, JOIN_BURST 0, TX_TIME 0
Highest transmit time in one hour
  865.0-868.0 MHz      0.000 s of  36 s
  868.0-868.6 MHz     30.912 s of  36 s
  869.4-869.65 MHz   213.688 s of 360 s
```

### Fichier CSV

```sh
build/downlinkscope -r tests/golden/smoke-d380.pcap -o resultat.csv
```

Les colonnes les plus utiles : `time_s` (heure), `dev_addr` (capteur), `class`
(état), `rx1_margin_ms` et `rx2_margin_ms` (marges), `rx1_answer` et `rx2_answer`
(codes de la passerelle), `radio_busy` (radio occupée). Le séparateur est la
virgule, et les nombres ont un point décimal.

## 6. Choisir `R` et `m`

Ces deux valeurs ne sont pas dans les paquets.

- `R` vient du serveur : c'est le délai RX1 du capteur. ChirpStack utilise 1 s par
  défaut, et The Things Stack recommande 5 s. Avec ChirpStack, réglez ce délai dans
  la région (`rx1_delay`) et dans le capteur. S'il est plus long dans le capteur
  seulement, le serveur attend la différence avant de répondre, et la liaison ne
  gagne pas de temps.
- `m` vient de la passerelle : 42,5 ms pour le programme `sx1302_hal`, et 32,5 ms
  pour l'ancien programme `packet_forwarder`. La passerelle simulée d'ELoRa, écrite par une autre équipe, demande
  aussi 32,5 ms : `bench/elora.sh` lance l'outil avec elle (`bench/README.md`).

Avec un mauvais `R`, presque tous les messages sont `NO_ORDER`, et l'outil donne la valeur à essayer :
`10 orders come 1 s after an uplink of their device, and R is 5 s: check -R`.

Si `R` a une seconde de moins que le réseau, les messages paraissent tous en `RX2`. L'outil écrit alors `10 orders come 5 s after an uplink of
their device, and R is 4 s: check -R, or the server uses only RX2`. La deuxième possibilité est normale avec le réglage `rx_window=2`.

L'outil prend une seule valeur de `R` pour tous les capteurs. Si quelques capteurs du réseau ont un autre délai, leurs réponses ont un
mauvais état, et l'outil ne le dit pas toujours. Lancez alors l'outil une fois pour chaque valeur, sur le même fichier de capture, et gardez dans chaque
fichier CSV seulement les lignes des capteurs qui ont cette valeur.

### Vérifier `m`

Regardez la ligne `Sign of the margin equal to the answer`. Si les deux nombres sont
différents, `m` ou `R` est faux, ou la passerelle garde les messages avant de les envoyer. S'ils
sont égaux, `m` est possible, mais ce n'est pas une preuve. Sans délai, tous les ordres ont des
centaines de millisecondes d'avance, et beaucoup de valeurs de `m` donnent deux nombres égaux.

La preuve demande des captures près d'une limite, là où la passerelle refuse environ la
moitié des ordres. Le programme `bench/secondary.py` mesure alors l'avance dont la
passerelle a réellement besoin :

1. Réglez le délai de la liaison près de la limite RX1, et faites deux captures. Faites-en
   deux autres près de la limite totale. Ces limites dépendent du temps de réponse du serveur, que
   `-d` mesure. Pour 341 ms, elles sont d'environ 307 ms et 403 ms dans un sens, avec les réglages par
   défaut de ChirpStack. Le capteur doit envoyer des messages confirmés, 50 ou plus pour chaque capture.
2. Créez un dossier avec un sous-dossier `runs`. Pour chaque capture, écrivez le fichier CSV :
   `build/downlinkscope -r a.pcap -o dossier/runs/a.tool.csv`.
3. Écrivez `dossier/runs.csv`, avec le délai dans un sens et un numéro de répétition :

   ```
   run,delay_ms,repetition
   a,306,1
   b,306,2
   c,402,1
   d,402,2
   ```

4. Lancez `python3 bench/secondary.py dossier`. Il cherche entre 290 et 320 ms, puis entre 392 et
   412 ms. Pour d'autres délais, donnez les vôtres, par exemple `--rx1 305:340 --rx2 400:422`.

La ligne `The gateway needs` donne l'avance mesurée pour RX1, puis pour RX2. Elle est un peu plus longue
que `m` : de 0,3 à 0,9 ms de plus sur le banc d'essai, le temps entre l'arrivée de l'ordre et la décision.

### Quand la marge est trop petite

Une marge négative signifie que l'ordre arrive trop tard. Souvent, vous ne pouvez pas changer le délai de la liaison. Quatre
réglages donnent plus de temps à l'ordre. Le tableau donne les limites mesurées sur le banc avec ChirpStack 4.20.1
(`data/*/limits.csv`), pour un seul sens de la liaison. La limite RX1 est le délai où la moitié des ordres pour RX1 arrive à temps.
La limite totale est celui où la moitié des réponses est perdue. Ces valeurs dépendent du temps de réponse de votre serveur, ici
311 ms : l'option `-d` le mesure. Une passerelle réelle garde un message jusqu'à 10 ms avant de l'envoyer. Cette attente s'ajoute au temps
du serveur, et elle réduit la limite RX1 de la moitié de sa durée.

| Réglage | Où | Limite RX1 | Limite totale | Coût |
|---|---|---|---|---|
| aucun changement | | 323 ms | 411 ms | |
| pont (ChirpStack Gateway Bridge) sur la passerelle | son fichier de configuration : l'adresse du serveur MQTT dans `[integration.mqtt.auth.generic]` | la même, selon le modèle | 823 ms | un programme de plus sur la passerelle, et `-d` ne mesure plus la liaison |
| délai RX1 de 5 s | à **deux** endroits : `rx1_delay=5` dans `[regions.network]` de la région, et le délai RX1 du profil des capteurs | 2 322 ms | 2 322 ms | le capteur attend 4 s de plus |
| fenêtre RX2 seulement | `rx_window=2` dans `[regions.network]` de la région | aucune | 823 ms | une seule bande de fréquences, et des réponses plus longues |
| déduplication plus courte | `deduplication_delay="50ms"` dans `[network]` de `chirpstack.toml` | 399 ms | 449 ms | les copies tardives des autres passerelles sont ignorées |

Un réglage ne donne pas de temps à la liaison : un délai RX1 plus long dans le profil des capteurs seulement. ChirpStack attend
alors la différence avant de répondre, et la limite RX1 reste à 323 ms.

**Si la liaison perd des paquets**, le pont sur la passerelle aide aussi. Une réponse en RX2 traverse alors la liaison deux fois au lieu de
quatre. Avec un délai de 380 ms et 5 % de pertes dans chaque sens, 8 % des réponses sont perdues au lieu de 18 %. Si le
délai est plus court, TCP a aussi le temps de retransmettre un paquet perdu : avec 100 ms et 10 % de pertes, 0,4 % au lieu de 17 %. Mais
une réponse retransmise arrive souvent trop tard pour RX1 : dans ce cas, 12 % des réponses partent en RX2.

**Si beaucoup de capteurs demandent une réponse**, réglez aussi RX2 à SF9 (`rx2_dr=3` dans la région, et le même débit dans le
profil des capteurs). Avec 50 capteurs et un délai de 100 ms, la radio émet alors 75 % des réponses au lieu de 49 %, et la
passerelle manque 23 % des messages montants au lieu de 38 %.

## 7. Messages d'erreur

| Message | Cause | Action |
|---|---|---|
| `Give the right one time with: sudo setcap ...` | le droit de capture est absent | voir la section 3 |
| `No such device exists` | mauvais nom d'interface | `ip link` |
| `unknown file format` | le fichier n'est pas une capture | utiliser un fichier pcap ou pcapng |
| `Permission denied` pour le fichier de `-o` ou de `-w` | l'utilisateur ne peut pas écrire dans ce dossier, aussi avec `sudo` (section 3) | choisir un dossier de cet utilisateur |
| `cannot give up the rights of root` | les variables `SUDO_UID` ou `SUDO_GID` ne sont pas des numéros | lancer le programme avec `sudo`, sans changer ces variables |
| `exactly one source is necessary` | `-r` et `-i` ensemble, ou aucun des deux | garder une seule source |
| `0 datagrams` à la fin | aucun trafic sur le port UDP 1700 | vérifier l'interface (`lo` si le pont est sur la passerelle) et l'adresse du serveur |
| `… malformed` à la fin | paquets que l'outil ne peut pas lire | la raison est entre parenthèses, et `-v` montre chaque paquet |
| `… check -R` à la fin | le délai RX1 du réseau n'est pas celui de `-R` | la section 6 |
| `… packets are missing: some classes can be wrong` | pendant une capture en direct, l'ordinateur n'a pas lu tous les paquets à temps. Un ordre perdu donne un mauvais état | recommencer avec `tcpdump`, puis analyser le fichier (section 3) |
| `a signal came before the end of the file` | Ctrl-C pendant la lecture d'un fichier | les résultats portent seulement sur la partie déjà lue : relancer la commande |
| `… are the maximum: the results end here` | plus de deux millions de messages, d'ordres ou de rapports | couper la capture en plusieurs fichiers, par exemple avec `editcap -i 86400` (un fichier par jour) |

Code de retour : 0 si tout va bien, 2 si les options sont fausses. Il est de 1 si la source ou un fichier de sortie a un
problème, si un signal arrête la lecture d'un fichier, ou si la capture a trop de messages. Les résultats déjà calculés sont quand même écrits.

## 8. Diagnostiquer la liaison

La passerelle ne marche pas, et personne ne sait pourquoi. `bench/diagnose.py` dit quelle partie est en
panne : le nom, le chemin ou le service. Lancez-le sur la passerelle, ou sur un ordinateur du même réseau, avec
l'adresse ou le nom du serveur qui est dans la configuration de la passerelle :

```sh
python3 bench/diagnose.py chirpstack.example.org
```

Il lui faut Python 3.11 et les fichiers du dossier `bench/`, sans droits d'administrateur. Il exécute quatre étapes et s'arrête à la première qui échoue :

1. **Le nom** : une requête DNS (le service qui donne l'adresse d'un nom).
2. **Le chemin** : `ping`. Certains serveurs n'y répondent pas. Ce n'est une panne que si l'étape 3 échoue aussi.
   Si l'utilisateur n'a pas le droit d'utiliser `ping`, ou si ce programme n'est pas installé, l'étape 3 décide.
3. **Le service** : un message `PULL_DATA`, comme une passerelle réelle. Le serveur doit répondre `PULL_ACK`.
4. **Le délai** : l'aller-retour, comparé aux limites de RX1 et de RX2 (section 5, « Où passe le temps »). Le calcul prend
   341 ms pour le temps de réponse du serveur. Donnez celui de votre serveur avec `--server-time` : `downlinkscope -d` le mesure.

La dernière ligne est la conclusion. Un nom mal écrit :

```
1. Name: FAIL, question to the DNS server 127.0.0.1
The name does not exist (NXDOMAIN). Check its spelling in the configuration of the gateway.
```

Une bonne liaison, sur une passerelle où l'utilisateur n'a pas le droit d'utiliser `ping` :

```
1. Name: not necessary, 10.10.2.2 is an address
2. Path: OK, the computer answers in step 3. No ping: this user has no right to use ping
3. Service: OK, PULL_ACK from UDP port 1700
4. Delay: round trip 0.1 ms (median of 5). RX1 needs less than 616.5 ms, RX2 less than 808.2 ms
All is good: the answers of the server can arrive in time for RX1.
```

Un mauvais port :

```
1. Name: OK, chirpstack.example.org is 127.0.0.1 (DNS server 127.0.0.1, 0.6 ms)
2. Path: OK, 3 of 3 answers to ping, round trip 0.1 ms
3. Service: FAIL, UDP port 1701 is closed (ICMP port unreachable)
The name is correct and the computer answers, but nothing listens on UDP port 1701.
```

| Code de retour | Conclusion | Que faire |
|---|---|---|
| 0 | `... can arrive in time for RX1` | rien : la liaison est bonne |
| 0 | `... in time only for RX2` | réduire le délai, ou changer un réglage du tableau de la section 6 |
| 3 | `The name does not exist` | corriger le nom dans la configuration de la passerelle |
| 3 | `The DNS server ... does not answer` | vérifier le réseau de la passerelle, puis essayer `--dns 9.9.9.9` |
| 3 | `... REFUSED`, `... SERVFAIL` | essayer un autre serveur DNS avec `--dns` |
| 3 | `... no IPv4 address` | ajouter un enregistrement A au nom, ou utiliser l'adresse |
| 4 | `... cannot be reached` | vérifier le câble, l'adresse et le routeur |
| 4 | `No answer ... and ping is not possible here` | les mêmes vérifications, et aussi le service |
| 5 | `... nothing listens on UDP port` | démarrer le service (Gateway Bridge), ou corriger le port |
| 5 | `... but not on UDP port` | ouvrir le port UDP 1700 dans le pare-feu, puis vérifier le service |
| 6 | `... no answer to a device can arrive in time` | changer un réglage du tableau de la section 6 |

- `-R` et `-m` ont le même sens que pour `downlinkscope` (section 6).
- N'utilisez jamais `--gateway-eui` avec l'identifiant d'une passerelle en service. Le serveur envoie les
  ordres à la dernière adresse qui a utilisé cet identifiant : la passerelle réelle ne les recevrait plus, jusqu'à
  son prochain `PULL_DATA`.
- Le programme ne lit pas `/etc/hosts`. Si le nom y est écrit, donnez l'adresse au programme.

## 9. Limites

- Le protocole Semtech UDP seulement. L'outil ne lit pas Basics Station, qui utilise
  WebSocket, en général avec TLS (le chiffrement est une option de ce protocole).
- Un message reçu par deux passerelles donne deux lignes. L'une des deux a l'état `COPY`, et les
  indicateurs comptent le message une seule fois.
- L'outil ne voit pas la radio. Il sait qu'un ordre est accepté, pas que le capteur a reçu la réponse.
- Une passerelle réelle garde un message montant jusqu'à 10 ms avant de l'envoyer, et parfois jusqu'à 110 ms sur une liaison lente.
  La marge calculée est alors trop grande de cette durée.
- L'outil garde chaque message en mémoire jusqu'à la fin : environ 100 Mo pour 139 000 messages avec leur réponse (556 000 paquets). Au-dessus de
  deux millions de messages, les résultats s'arrêtent. Les lignes de `-v` et les alarmes `REPLAY` et `JOIN_BURST` continuent.

La définition exacte de chaque sortie est dans `docs/spec/SPEC.md` (sections 8 à
13). Le banc d'essai a sa propre notice : `bench/README.md`.
