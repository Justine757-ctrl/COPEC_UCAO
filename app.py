"""Point d'entrée principal pour lancer l'application en local."""

from app import create_app

app = create_app()

if __name__ == "__main__":
    # En développement : python app.py
    app.run(host="127.0.0.1", port=5000, debug=True)
