# Distributed Backup Web App

Prototype web Flask pour une plateforme de sauvegarde distribuée destinée aux petites entreprises.

## Installation

```bash
cd distributed_backup_webapp
python -m venv venv
```

### Windows

```bash
venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

### macOS / Linux

```bash
source venv/bin/activate
pip install -r requirements.txt
python app.py
```

Puis ouvrir dans le navigateur :

```text
http://127.0.0.1:5000
```

## Démonstration

1. Ouvrir la page web.
2. Choisir un fichier et cliquer sur "Sauvegarder".
3. Voir la distribution des blocs dans les nœuds.
4. Restaurer le fichier.
5. Simuler une panne en renommant `nodes/node1` en `nodes/node1_down`.
6. Cliquer sur "Vérifier le système".
7. Cliquer sur "Réparer les copies".
