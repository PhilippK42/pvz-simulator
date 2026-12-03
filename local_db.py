"""Локальный PostgreSQL для учебной демонстрации без системной установки.

Сервер слушает только 127.0.0.1. Кластер в .pgdata сохраняется между запусками.
"""

from __future__ import annotations

from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
BIN = ROOT / ".postgres" / "pgsql" / "bin"
DATA = ROOT / ".pgdata"
PORT_FILE = DATA / "server_port"
HISTORY_BACKUP = ROOT / "db" / "history.dump"
CLUSTER_TEMPLATE = ROOT / "db" / "postgres16-template.zip"


def program(name: str) -> str:
    path = BIN / f"{name}.exe"
    if not path.exists():
        raise RuntimeError(f"Не найден {path}. Нужен архив PostgreSQL в папке .postgres.")
    return str(path)


def prepare_cluster() -> None:
    if (DATA / "PG_VERSION").is_file():
        return
    # The bundled cluster avoids initdb's Windows encoding issue on Cyrillic paths.
    with TemporaryDirectory(prefix=".pvz-db-", dir=ROOT) as staging:
        cluster = Path(staging) / "cluster"
        with ZipFile(CLUSTER_TEMPLATE) as archive:
            archive.extractall(cluster)
        try:
            # A failed older launch can leave an empty directory.
            if DATA.is_dir() and not any(DATA.iterdir()):
                DATA.rmdir()
            cluster.rename(DATA)
        except FileExistsError:
            if not (DATA / "PG_VERSION").is_file():
                raise RuntimeError(f"Папка {DATA} уже содержит файлы незавершённой базы.")


def free_port() -> int:
    preferred = int(PORT_FILE.read_text().strip()) if PORT_FILE.exists() else 55432
    for port in dict.fromkeys([preferred, *range(55432, 55500)]):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    raise RuntimeError("Нет свободного порта для локальной базы (55432–55499).")


def ensure_local_db() -> str:
    prepare_cluster()
    status = subprocess.run(
        [program("pg_ctl"), "-D", str(DATA), "status"],
        capture_output=True, text=True,
    )
    if status.returncode != 0:
        port = free_port()
        subprocess.run(
            [program("pg_ctl"), "-D", str(DATA), "-l", str(ROOT / ".postgres-server.log"),
             "-o", f"-h 127.0.0.1 -p {port}", "-w", "start"],
            check=True,
        )
        PORT_FILE.write_text(str(port), encoding="ascii")
    else:
        # PostgreSQL stores its actual listening port on line 4 of this file.
        port = int((DATA / "postmaster.pid").read_text().splitlines()[3])
        PORT_FILE.write_text(str(port), encoding="ascii")

    common = ["-h", "127.0.0.1", "-p", str(port), "-U", "pvz_user"]
    found = subprocess.run(
        [program("psql"), *common, "-d", "postgres", "-Atc",
         "SELECT 1 FROM pg_database WHERE datname='pvz_sim'"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    if found != "1":
        subprocess.run([program("createdb"), *common, "pvz_sim"], check=True)

    tables = subprocess.run(
        [program("psql"), *common, "-d", "pvz_sim", "-Atc",
         "SELECT to_regclass('public.experiments')"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    if not tables:
        if HISTORY_BACKUP.is_file():
            subprocess.run(
                [program("pg_restore"), *common, "--dbname=pvz_sim", "--single-transaction",
                 "--no-owner", "--no-privileges", str(HISTORY_BACKUP)],
                check=True,
            )
        else:
            subprocess.run(
                [program("psql"), "-v", "ON_ERROR_STOP=1", *common,
                 "-d", "pvz_sim", "-f", str(ROOT / "db" / "schema.sql")],
                check=True,
            )
    dsn = f"host=127.0.0.1 port={port} dbname=pvz_sim user=pvz_user"
    from storage import ensure_schema
    ensure_schema(dsn)
    return dsn


if __name__ == "__main__":
    print("PostgreSQL готов:", ensure_local_db())
