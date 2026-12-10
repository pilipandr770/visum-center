"""Служебные команды.

    python -m app.manage create-admin --email boss@example.com --name "Имя"

Пароль спрашивается в терминале (или берётся из переменной ADMIN_PASSWORD для автоматизации).
Если пользователь с такой почтой уже есть, он становится суперадмином и получает новый пароль.
"""
import argparse
import getpass
import os
import sys
from datetime import datetime, timezone

from sqlalchemy import select

from . import security
from .db import SessionLocal, init_db
from .models import AuditLog, User
from .routes_auth import EMAIL_RE


def create_admin(email: str, name: str, password: str) -> str:
    email = email.strip().lower()
    if not EMAIL_RE.match(email):
        raise SystemExit("Некорректный email")
    if len(password) < 12:
        raise SystemExit("Пароль суперадмина должен быть не короче 12 символов")
    init_db()
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(email=email, consent_at=datetime.now(timezone.utc))
            db.add(user)
        user.full_name = name.strip()[:200] or user.full_name
        user.password_hash = security.hash_password(password)
        user.role = "admin"
        user.is_active = True
        db.commit()
        db.add(AuditLog(user_id=user.id, action="cli_admin_set"))
        db.commit()
        return user.id


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.manage")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("create-admin", help="создать суперадмина или повысить существующего пользователя")
    p.add_argument("--email", required=True)
    p.add_argument("--name", default="")
    args = parser.parse_args(argv)

    if args.cmd == "create-admin":
        password = os.getenv("ADMIN_PASSWORD") or ""
        if not password:
            if not sys.stdin.isatty():
                raise SystemExit("Задайте ADMIN_PASSWORD или запустите команду в терминале")
            password = getpass.getpass("Пароль (не короче 12 символов): ")
            if password != getpass.getpass("Повторите пароль: "):
                raise SystemExit("Пароли не совпадают")
        uid = create_admin(args.email, args.name, password)
        print(f"Суперадмин готов: {args.email} (id {uid})")


if __name__ == "__main__":
    main()
