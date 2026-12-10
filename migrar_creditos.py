from app import create_app, db
import models  # noqa: F401


def migrar():
    app = create_app()
    with app.app_context():
        db.create_all()
        print("Tablas de Créditos / Apartados creadas o verificadas exitosamente.")


if __name__ == '__main__':
    migrar()
