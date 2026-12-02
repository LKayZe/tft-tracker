# TFT LP Tracker

Bot Discord qui suit les **ranked TFT** de tes potes :

- 🎮 **Game en cours** : message dès qu'un joueur suivi lance une ranked (regroupé si plusieurs potes sont dans la même game).
- 🏁 **Résultat de fin de game** : placement, durée, **changement de rang avec LP gagnés/perdus**, composition (icônes, étoiles, objets), augments, traits actifs, tacticien en vignette.
- 🏆 **/leaderboard** : classement des joueurs suivis + rang moyen.

## 1. Inviter le bot sur ton serveur

Ouvre ce lien et choisis ton serveur :

https://discord.com/oauth2/authorize?client_id=1577614972698103928&scope=bot+applications.commands&permissions=379904

(Permissions : voir les salons, envoyer des messages, liens intégrés, joindre des fichiers, lire l'historique, emojis externes.
Aucun « Privileged Gateway Intent » n'est nécessaire.)

### Ajouter le bot sur un autre serveur

Même lien d'invitation, ouvert par quelqu'un qui a la permission « Gérer le serveur » sur ce serveur.
Laisse `DEV_GUILD_ID` **vide** dans `.env` (sinon les commandes n'existent que sur ton serveur de test), relance le bot,
puis sur le nouveau serveur : `/setchannel` et `/track`. Chaque serveur a son propre salon et sa propre liste de joueurs.

## 2. Configurer

1. Copie `.env.example` en `.env`.
2. Remplis `DISCORD_TOKEN` et `RIOT_API_KEY`.
3. Conseillé pour les tests : mets l'ID de ton serveur dans `DEV_GUILD_ID` → les commandes slash apparaissent tout de suite.
   (Discord → Paramètres → Avancés → Mode développeur, puis clic droit sur le serveur → *Copier l'identifiant du serveur*.)

## 3. Lancer

**Windows** : double-clic sur `start.bat` (Python 3.10+ requis — https://www.python.org/downloads/, coche « Add python.exe to PATH »).
Le premier lancement installe les dépendances.

**Mac / Linux** : `./start.sh`

Tu dois voir `Connecté en tant que ...` dans la console.

## 4. Utiliser

| Commande | Effet |
|---|---|
| `/setchannel` | Le salon où le bot poste (à faire une fois, réservé aux admins) |
| `/track Pseudo#TAG [région]` | Suivre un joueur (région par défaut : `DEFAULT_REGION`) |
| `/untrack Pseudo#TAG` | Arrêter de suivre |
| `/list` | Joueurs suivis (🔴 = en game) |
| `/leaderboard` | Classement |
| `/lastgame Pseudo#TAG` | Affiche la carte de sa dernière ranked — pratique pour tester sans jouer |
| `/diagnostic Pseudo#TAG` | Montre ce que l'API Riot répond pour ce joueur (rang, game en cours, historique) |

## Bon à savoir

- **Clé Riot de dev = 24 h.** Environ 3 h avant l'expiration, le bot poste une alerte (avec mention) sur le serveur
  configuré par `KEY_ALERT_GUILD_ID`, puis une autre si la clé expire. Régénère-la sur developer.riotgames.com,
  colle-la dans `.env` et enregistre : le bot la recharge tout seul, sans redémarrage, et confirme dans Discord.
  Une clé qui marche encore après 25 h est considérée comme permanente (clé personnelle) : plus d'alertes.
- **Délai** : le bot vérifie toutes les 60 s (`POLL_SECONDS`). La carte de résultat arrive en général 1 à 5 min après la fin de la game,
  le temps que Riot publie le match et mette à jour les LP.
- **Calcul des LP** : l'API Riot ne donne pas les LP d'une game. Le bot note le rang au lancement de la game et le compare à celui
  d'après (promotions et rétrogradations comprises). S'il a raté une game, il la rattrape via l'historique.
- **Nouveau set** : noms et icônes viennent de CommunityDragon. Depuis Unreal Engine, les nouveaux sets sont
  d'abord publiés sur explore.communitydragon.org : le bot y prend les portraits d'unités et les emblèmes
  quand l'ancien export (version en ligne + PBE) ne les a pas encore. Les noms français n'y sont pas : le bot
  affiche alors un nom de secours (« Galio » pour `DA_Galio19`). `/refresh` met à jour les anciennes cartes.
- **Icônes** : le bot crée lui-même ses emojis (unités, objets, rangs) au fil des games. La toute première carte peut donc prendre
  un peu plus de temps. Les noms et icônes viennent de CommunityDragon et se mettent à jour automatiquement à chaque nouveau set.
- **Données** : tout est stocké dans `data/tracker.db` (SQLite). Pour déménager le bot sur un serveur, copie le dossier `data/`.

- **Si Riot refuse l'endpoint « game en cours » (403)** : le bot le détecte, coupe le message « game en cours » et
  récupère quand même chaque résultat de fin de game via l'historique des matchs (vérifié chaque minute). Il réessaie toutes les 30 min.

## Héberger sur AWS EC2 avec déploiement automatique

Chaque push sur `main` lance les tests, puis — s'ils passent — copie le code sur le serveur et relance le bot
(workflow `.github/workflows/deploy.yml`). Le `.env` et `data/` restent sur le serveur et ne sont jamais écrasés.

> ⚠️ **Plan gratuit AWS** : un compte neuf a 100 $ de crédits (jusqu'à 200 $) pour **6 mois maximum**.
> À la fin, AWS **ferme le compte** si tu n'es pas passé au plan payant (environ 10-12 $/mois ensuite pour ce bot).
> Note-toi la date de fin dans ton agenda.

### Une seule fois

1. **Créer la machine** (console AWS → région **Europe (Paris)** en haut à droite → *EC2 → Launch instance*) :
   - *Name* : `tft-tracker`
   - *AMI* : **Ubuntu Server 24.04 LTS** (« Free tier eligible »)
   - *Instance type* : **t3.micro** (« Free tier eligible », 1 Go de RAM)
   - *Key pair* : *Create new key pair* → type **ED25519**, format **.pem** → le fichier se télécharge : garde-le précieusement
   - *Network settings* : cocher **Allow SSH traffic from Anywhere** (0.0.0.0/0) — GitHub Actions se connecte
     depuis des adresses qui changent ; l'accès reste protégé par la clé SSH
   - *Storage* : 10 Go (gp3)
   - *Launch instance*, puis note l'**adresse IPv4 publique** de l'instance.
   - Conseillé : *EC2 → Elastic IPs → Allocate* puis *Associate* à l'instance, sinon l'adresse change à chaque
     arrêt/redémarrage de la machine (il faudrait alors mettre à jour les secrets GitHub).
2. **Se connecter depuis Windows** (PowerShell, dans le dossier du bot) :
   ```powershell
   # une seule fois : sinon ssh refuse la clé (« UNPROTECTED PRIVATE KEY FILE »)
   icacls C:\chemin\vers\tft-tracker.pem /inheritance:r /grant:r "$($env:USERNAME):R"
   scp -i C:\chemin\vers\tft-tracker.pem deploy\setup-server.sh ubuntu@IP:
   ssh -i C:\chemin\vers\tft-tracker.pem ubuntu@IP
   ```
3. **Installer** (sur le serveur) : `sudo bash setup-server.sh`. Le script installe Docker, crée l'utilisateur
   `deploy`, génère la clé de déploiement et affiche les 3 secrets à copier.
4. **Ajouter les secrets GitHub** (*Settings → Secrets and variables → Actions*) :
   `DEPLOY_HOST`, `DEPLOY_KNOWN_HOSTS`, `DEPLOY_SSH_KEY`.
5. **Remplir le `.env` du serveur** : `sudo nano /opt/tft-tracker/.env`, puis `sudo shred -u /root/tft-deploy-key`.
6. **Premier déploiement** : onglet *Actions → CI/CD → Run workflow*.
7. **Arrêter le bot sur ton PC** : deux bots avec le même token répondraient deux fois.

Pour garder l'historique, copie ta base avant le premier déploiement :
`scp -i tft-tracker.pem data\tracker.db ubuntu@IP:` puis sur le serveur
`sudo mv tracker.db /opt/tft-tracker/data/ && sudo chown deploy:deploy /opt/tft-tracker/data/tracker.db`.

### Ensuite

- Déployer = `git push` sur `main`. Une pull request lance seulement les tests.
- Voir les logs : `ssh -i tft-tracker.pem ubuntu@IP` puis `cd /opt/tft-tracker && sudo docker compose logs -f`.
- Changer la clé Riot : `sudo nano /opt/tft-tracker/.env` (rechargée automatiquement, pas besoin de redémarrer).

## Alternative : Oracle Cloud (gratuit sans limite de durée)

Même principe qu'EC2, seule la création de la machine change :

### Une seule fois

1. **Créer la machine** (cloud.oracle.com → *Compute → Instances → Create instance*) :
   - *Image* : **Canonical Ubuntu 24.04**
   - *Shape* : **VM.Standard.E2.1.Micro** (« Always Free-eligible »), ou Ampere **VM.Standard.A1.Flex** (1 OCPU, 6 Go) si disponible
   - *Networking* : laisser « Assign a public IPv4 address » coché
   - *Add SSH keys* : « Generate a key pair for me » → **Save private key** (garde ce fichier, c'est ta clé d'accès)
   - *Create*, puis note l'**adresse IP publique** de l'instance.
2. **Se connecter depuis Windows** (PowerShell, dans le dossier du bot) :
   ```powershell
   # une seule fois : sinon ssh refuse la clé (« UNPROTECTED PRIVATE KEY FILE »)
   icacls C:\chemin\vers\ta-cle.key /inheritance:r /grant:r "$($env:USERNAME):R"
   scp -i C:\chemin\vers\ta-cle.key deploy\setup-server.sh ubuntu@IP:
   ssh -i C:\chemin\vers\ta-cle.key ubuntu@IP
   ```
3. **Installer** (sur le serveur) : `sudo bash setup-server.sh`. Le script installe Docker, crée l'utilisateur
   `deploy`, génère la clé de déploiement et affiche les 3 secrets à copier.
4. **Ajouter les secrets GitHub** (*Settings → Secrets and variables → Actions*) :
   `DEPLOY_HOST`, `DEPLOY_KNOWN_HOSTS`, `DEPLOY_SSH_KEY`.
5. **Remplir le `.env` du serveur** : `sudo nano /opt/tft-tracker/.env`, puis `sudo shred -u /root/tft-deploy-key`.
6. **Premier déploiement** : onglet *Actions → CI/CD → Run workflow*.
7. **Arrêter le bot sur ton PC** : deux bots avec le même token répondraient deux fois.

Pour garder l'historique, copie ta base avant le premier déploiement :
`scp -i ta-cle.key data\tracker.db ubuntu@IP:` puis sur le serveur
`sudo mv tracker.db /opt/tft-tracker/data/ && sudo chown deploy:deploy /opt/tft-tracker/data/tracker.db`.

> ⚠️ Oracle peut arrêter les machines gratuites qu'il juge inactives (CPU très bas pendant 7 jours), ce qui est
> le cas d'un bot Discord. Passer le compte en *Pay As You Go* évite ces arrêts ; les ressources Always Free
> restent gratuites tant qu'on ne crée rien d'autre.

## Tests

```bash
pip install pytest
python -m pytest -q
```
