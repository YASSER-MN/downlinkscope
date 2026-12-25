# Notice d'utilisation de DownlinkScope

DownlinkScope mesure les réponses qui n'arrivent pas à temps à une passerelle
LoRaWAN. Il lit le trafic UDP entre la passerelle et le serveur (protocole
Semtech, port 1700). Il est passif : il n'envoie aucun paquet et ne déchiffre
aucune donnée.

## 1. Installer

Sur Debian 13 ou Ubuntu 24.04 :

```sh
sudo apt install build-essential pkg-config libpcap-dev libssl-dev
make
```

Le programme est `build/downlinkscope`. Il n'a pas besoin d'installation.
`make test` lance les tests, sans droits d'administrateur.

## 2. Premier essai, sans réseau

Le dépôt contient de vraies captures du banc d'essai. Cette commande analyse dix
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

Aucune réponse n'est arrivée à temps pour RX1, et les dix sont arrivées à temps
pour RX2.

## 3. Capturer en direct

La capture a besoin d'un droit. Deux possibilités :

```sh
sudo build/downlinkscope -i eth0 -s                  # pour une seule fois
sudo setcap cap_net_raw+ep build/downlinkscope       # pour toujours, sans sudo ensuite
```

- Remplacez `eth0` par le nom de l'interface (`ip link` donne la liste).
- Arrêtez avec Ctrl-C. Le programme lit d'abord les derniers paquets, puis écrit
  le résultat.
- Capturez du côté de la passerelle. L'heure de capture est alors l'heure de la
  passerelle, et la marge est exacte.
- Ajoutez `-w capture.pcap` pour garder les paquets. L'analyse de ce fichier avec
  `-r` donne le même résultat.

## 4. Options

| Option | Effet |
|---|---|
| `-r FICHIER` | lire un fichier de capture (pcap ou pcapng) |
| `-i NOM` | capturer sur une interface |
| `-w FICHIER` | avec `-i` : enregistrer les paquets capturés |
| `-v` | écrire une ligne pour chaque paquet décodé |
| `-s` | écrire les indicateurs à la fin |
| `-d` | écrire le temps de la liaison et celui du serveur, pour chaque passerelle |
| `-o FICHIER` | écrire un fichier CSV, une ligne pour chaque message montant |
| `-R SECONDES` | délai de la fenêtre RX1, de 1 à 15 (défaut : 1) |
| `-m MS` | temps dont la passerelle a besoin avant une émission (défaut : 42.5) |

Il faut exactement une source, `-r` ou `-i`. Les autres options se combinent.

## 5. Lire le résultat

### Les états d'un message

| État | Signification |
|---|---|
| `RX1` | la passerelle a accepté la réponse pour la première fenêtre |
| `RX2` | elle a accepté la réponse pour la deuxième fenêtre |
| `LOST` | le serveur a envoyé une réponse, et la passerelle ne l'a pas acceptée |
| `NO_ORDER` | aucune réponse du serveur n'est arrivée |
| `COPY` | une autre passerelle a reçu le même message, et sa ligne donne l'état |

« Acceptée » signifie que la réponse est dans la file d'attente de la passerelle.
Si la radio émet déjà un autre message à ce moment, la passerelle abandonne la
réponse sans le dire au serveur. L'outil calcule ce cas : `Accepted orders with
a busy radio`.

### La marge

La marge est l'avance de la réponse, en millisecondes. Au-dessus de 0, la
réponse arrive à temps. `-s` donne sa distribution, et `-o` sa valeur pour chaque
message.

### Où passe le temps

`-d` sépare le temps de la liaison (`Round trip`, aller et retour) et le temps du serveur
(`Server`). La dernière ligne donne le plus long aller-retour qui permet encore RX1, puis RX2 :

```
Gateway d15c000000000001: 10 uplinks, 10 with a round trip, 10 with an order
                           min        5 %       50 %       95 %        max
  Round trip in ms     761.008    761.008    762.316    762.472    762.472
  Server in ms         331.227    331.227    339.095    342.526    342.526
  RX1 in time up to a round trip of 618.405 ms, RX2 up to 809.202 ms
```

Ici, l'aller-retour dure 762 ms : trop pour RX1, assez court pour RX2. La limite de RX2 est valable
si le serveur envoie la deuxième réponse seulement après un refus, comme ChirpStack par défaut.

Si plusieurs passerelles reçoivent les messages, `-d` compte aussi les réponses perdues qui
seraient arrivées à temps par une autre passerelle. Avec une capture pour chaque passerelle,
`mergecap` les réunit. Leurs horloges doivent être d'accord à une milliseconde près.

### Les réponses vraiment émises

Une passerelle envoie un rapport toutes les 30 secondes, avec le nombre de paquets qu'elle a émis
(`txnb`). S'il y en a deux ou plus, `-s` ajoute un tableau : les réponses acceptées, les réponses
émises, et la différence. Une différence positive montre des réponses que le serveur croit parties, et
que l'antenne n'a jamais émises.

### Le fichier CSV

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
  pour l'ancien programme `packet_forwarder`.

Avec un mauvais `R`, presque tous les messages sont `NO_ORDER`.

### Vérifier `m`

Regardez la ligne `Sign of the margin equal to the answer`. Si les deux nombres sont
différents, `m` ou `R` est faux, ou la passerelle a refusé des réponses pour une autre raison
qu'un retard. S'ils sont égaux, `m` est possible, mais ce n'est pas une preuve. Sans délai, toutes
les réponses ont des centaines de millisecondes d'avance, et beaucoup de valeurs de `m` donnent
deux nombres égaux.

La preuve demande des captures près d'une limite, là où la passerelle refuse environ la
moitié des réponses. Le programme `bench/secondary.py` mesure alors le temps dont la
passerelle a vraiment besoin :

1. Réglez le délai de la liaison près de la limite de RX1, et faites deux captures. Faites-en
   deux autres près de la limite de RX2. Avec les réglages par défaut de ChirpStack, ces limites
   sont environ 307 ms et 403 ms dans un sens. Le capteur doit envoyer des messages confirmés,
   50 ou plus pour chaque capture.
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

4. Lancez `python3 bench/secondary.py dossier`. Si vos délais sont loin de 307 et de 403 ms, donnez
   les vôtres : `--rx1 290:320 --rx2 392:412`.

La ligne `The gateway needs` donne le temps mesuré pour RX1, puis pour RX2. Il est un peu plus long
que `m` : 0,7 ms de plus sur le banc d'essai, le temps entre l'arrivée de l'ordre et la décision.

## 7. Messages d'erreur

| Message | Cause | Action |
|---|---|---|
| `Use sudo, or give the right one time` | le droit de capture est absent | voir la section 3 |
| `No such device exists` | mauvais nom d'interface | `ip link` |
| `unknown file format` | le fichier n'est pas une capture | utiliser un fichier pcap ou pcapng |
| `exactly one source is necessary` | `-r` et `-i` ensemble, ou aucun des deux | garder une seule source |
| `0 datagrams` à la fin | aucun trafic sur le port UDP 1700 | vérifier l'interface et l'adresse du serveur |
| `… malformed` à la fin | paquets que l'outil ne peut pas lire | la raison est entre parenthèses, et `-v` montre chaque paquet |

Code de retour : 0 si tout va bien, 1 si la source ou le fichier de sortie a un
problème, 2 si les options sont fausses.

## 8. Limites

- Le protocole Semtech UDP seulement. L'outil ne lit pas Basics Station, qui utilise
  WebSocket, en général avec TLS (le chiffrement est une option de ce protocole).
- Un message reçu par deux passerelles donne deux lignes. L'une des deux a l'état `COPY`, et les
  indicateurs comptent le message une seule fois.
- L'outil ne voit pas la radio. Il sait qu'une réponse est acceptée, et non que le
  capteur l'a reçue.

La définition exacte de chaque sortie est dans `docs/spec/SPEC.md` (sections 8 à
11, et 13). Le banc d'essai a sa propre notice : `bench/README.md`.
