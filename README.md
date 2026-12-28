# TFT LP Tracker

Bot Discord qui suit les **ranked TFT** de tes potes :

- 🎮 **Game en cours** : message dès qu'un joueur suivi lance une ranked (regroupé si plusieurs potes sont dans la même game),
  avec les 8 joueurs du lobby classés par rang et le rang moyen.
- 🏁 **Résultat de fin de game** : placement, durée, **changement de rang avec LP gagnés/perdus**, composition (icônes, étoiles, objets), augments, traits actifs, tacticien en vignette.
- 🏆 **/leaderboard** : classement des joueurs suivis + rang moyen.
- 📅 **Récap quotidien** : à minuit, bilan de la journée dans le salon du serveur — LP gagnés/perdus par joueur,
  nombre de games, placement moyen et rang actuel. Rien n'est posté si personne n'a joué.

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
| `/profil Pseudo#TAG` | Fiche d'un joueur (suivi ou non) : rang Classé et Double Up (parties, top 4), place exacte en EUW pour les Master et +, progression en LP du jour et des 7 derniers jours (joueurs suivis), 20 dernières ranked (placements, moyenne, top 4, série), synergies et champions les plus joués, bouton vers la page tactics.tools du joueur |
| `/setkey <clé>` | Remplace la clé API Riot (serveur `KEY_ALERT_GUILD_ID` uniquement, réservé à `KEY_ALERT_USER_ID`) |

Chaque carte de résultat a un bouton **👀 Voir le lobby** : il affiche, à la seule personne qui clique, une image
des 8 joueurs de la partie (place, pseudo, niveau, champions avec étoiles et objets ; les joueurs suivis sont
surlignés). `/refresh` ajoute ce bouton aux anciennes cartes.

## Bon à savoir

- **Clé Riot** : le bot utilise une clé personnelle (developer.riotgames.com → l'app TigreTFTtracker), qui
  n'expire pas. Pour en changer :
  - **sur Coolify** : remplace `RIOT_API_KEY` dans *Environment Variables* puis clique **Restart** ;
  - **`/setkey <clé>`** : la commande n'existe que sur le serveur `KEY_ALERT_GUILD_ID` et seul `KEY_ALERT_USER_ID`
    peut l'utiliser. Le bot teste la clé auprès de Riot, l'adopte tout de suite si elle marche (sinon il garde
    l'ancienne) et répond en message éphémère. La clé est gardée dans `tracker.db` : elle survit aux redémarrages,
    tant que `RIOT_API_KEY` n'est pas modifiée entre-temps (dans ce cas, c'est la valeur de l'environnement qui gagne) ;
  - **en local** : colle-la dans `.env` et enregistre : le bot la recharge tout seul, sans redémarrage.
- **Récap de minuit** : heure de Paris par défaut (`RECAP_TZ` pour changer de fuseau). Si une game finie juste
  avant minuit n'est pas encore publiée par Riot, le bot attend jusqu'à 15 min pour l'inclure. Seules les games
  dont les LP sont connus comptent dans le total (les autres sont signalées « sans LP connus »).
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

## Héberger avec Coolify (déploiement automatique)

Le bot tourne sur un VPS (ex. AWS EC2 **t3.small**, 2 Go de RAM minimum pour Coolify) où est installé
[Coolify](https://coolify.io). Chaque push sur `main` lance les tests, puis — s'ils passent — demande à Coolify
de reconstruire l'image et de relancer le bot (workflow `.github/workflows/deploy.yml`).
Une pull request lance seulement les tests.

```
git push main ──► GitHub Actions : pytest ──► POST /api/v1/deploy ──► Coolify : build Dockerfile ──► bot relancé
                                      └─ échec : rien n'est déployé, l'ancienne version continue de tourner
```

### Une seule fois

1. **Le serveur** : Ubuntu 24.04, ports **22, 80 et 443** ouverts (Security Group). Docker doit venir
   du dépôt officiel (`curl -fsSL https://get.docker.com | sudo sh`), **pas de snap** : Coolify ne le supporte pas.
2. **Installer Coolify** (en root sur le serveur) : `curl -fsSL https://cdn.coollabs.io/coolify/install.sh | bash`,
   puis créer le compte admin dans les 10 minutes sur `http://IP:8000`. Activer la 2FA (*Profile*).
3. **HTTPS** : *Settings → URL* = `https://coolify.<IP>.sslip.io` (ou ton domaine). Coolify obtient un certificat
   Let's Encrypt tout seul. Ensuite, le port 8000 peut être fermé dans le Security Group.
4. **Accès au repo privé** : *Keys & Tokens → Private Keys → Generate ED25519*, puis ajouter la clé publique dans
   GitHub (*Settings → Deploy keys*, **lecture seule**).
5. **La ressource** : projet → *New resource → Private Repository (with Deploy Key)* :
   - dépôt `git@github.com:LKayZe/tft-tracker.git`, branche `main`, build pack **Dockerfile** ;
   - *Domains* : aucun (le bot n'a pas de site web) ;
   - *Persistent Storage* : volume monté sur **`/app/data`** (sinon `tracker.db` est perdu à chaque déploiement) ;
   - *Healthcheck* : type *Container command*, commande `python -m tracker.healthcheck`,
     intervalle 60 s, timeout 10 s, 3 essais, start period 120 s ;
   - *Advanced → Container naming* : **Consistent name (no rolling updates)**, sinon deux bots tournent
     en même temps pendant chaque déploiement et répondent en double ;
   - *Environment Variables* : `DISCORD_TOKEN`, `RIOT_API_KEY`, `DEFAULT_REGION` (et **pas** de `DEV_GUILD_ID`).
6. **CI/CD** :
   - *Settings → Advanced → API access* : activé ;
   - *Keys & Tokens → API Tokens* : token avec la permission **deploy**, limité à la ressource tft-tracker ;
   - GitHub, *Settings → Secrets and variables → Actions* : `COOLIFY_URL` (ex. `https://coolify.<IP>.sslip.io`,
     sans `/` final) et `COOLIFY_TOKEN` ;
   - l'UUID de la ressource (visible dans son URL Coolify) est dans `APP_UUID` du workflow.
7. **Arrêter le bot partout ailleurs** : deux bots avec le même token répondraient deux fois.

Pour garder l'historique, copie le contenu de `data/` dans le volume **avant** le premier démarrage
(sur le serveur : `docker volume create <nom-du-volume>` puis extraire les fichiers dans
`/var/lib/docker/volumes/<nom-du-volume>/_data`).

### Ensuite

- Déployer = `git push` sur `main` (ou *Actions → CI/CD → Run workflow*).
- Logs : ressource tft-tracker → *Runtime Logs* (le bot) et *Deployment Logs* (les builds).
- Changer la clé Riot : voir « Bon à savoir » ci-dessus.
- Le token `COOLIFY_TOKEN` expire (1 an par défaut) : si un déploiement échoue en **401**, recrée-le et mets à jour le secret.

### Lancer avec Docker sans Coolify

`docker compose up -d --build` dans le dossier du bot (avec un `.env` rempli) : c'est ce que fait
`docker-compose.yml`. Utilise **`docker compose`** (Compose v2) : l'ancien `docker-compose` 1.x plante avec
`KeyError: 'ContainerConfig'` sur les versions récentes de Docker.

## Tests

```bash
pip install pytest
python -m pytest -q
```
