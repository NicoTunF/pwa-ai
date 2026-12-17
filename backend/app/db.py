# Las anotaciones no se evalúan al cargar: las pruebas (eval/) reemplazan pyodbc por un módulo vacío
from __future__ import annotations

import os

import pyodbc


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def is_db_configured() -> bool:
    return all(_env(k) for k in ("DB_cloudf_HOST", "DB_cloudf_DATABASE", "DB_cloudf_USERNAME"))


def _connection_string() -> str:
    host = _env("DB_cloudf_HOST")
    port = _env("DB_cloudf_PORT", "1433")
    encrypt = "yes" if _env("DB_SSL") == "true" else "no"
    # Por defecto acepta certificados autofirmados (común en servidores internos)
    trust_cert = "no" if _env("DB_TRUST_SERVER_CERT") == "false" else "yes"
    return (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={host},{port};"
        f"DATABASE={_env('DB_cloudf_DATABASE')};"
        f"UID={_env('DB_cloudf_USERNAME')};"
        f"PWD={{{_env('DB_cloudf_PASSWORD').replace('}', '}}')}}};"
        f"Encrypt={encrypt};"
        f"TrustServerCertificate={trust_cert};"
    )


def get_connection() -> pyodbc.Connection:
    return pyodbc.connect(_connection_string(), timeout=15)
