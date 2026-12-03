"""
database.py - Módulo de acceso a datos para la aplicación de gestión de equipos biométricos.

Proporciona la clase BiometricDatabase que gestiona la conexión a PostgreSQL
y ejecuta consultas parametrizadas para buscar equipos por serial e IMEI.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from typing import Any, Optional

import psycopg2
from psycopg2.extras import RealDictCursor

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")


class DatabaseError(Exception):
    """Excepción personalizada para errores de base de datos."""
    pass


class BiometricDatabase:
    """
    Gestiona la conexión a PostgreSQL y las consultas de equipos biométricos.

    Soporta carga/guardado de configuración en config.json y ejecución asíncrona
    de consultas parametrizadas usando INNER JOINs entre equipo, modelo, marca y lote.
    """

    # Columnas devueltas por la consulta principal (orden importante)
    RESULT_COLUMNS = [
        "id_equipo",
        "serial_etiqueta",
        "imei",
        "nombre_marca",
        "nombre_modelo",
        "codigo_lote",
        "descripcion_original",
        "fecha_ingreso",
        "fecha_registro",
    ]

    def __init__(self) -> None:
        self._connection: Optional[psycopg2.extensions.connection] = None
        self._config: dict[str, Any] = {}
        self.load_config()

    # ------------------------------------------------------------------ #
    # Configuración de conexión
    # ------------------------------------------------------------------ #
    def load_config(self) -> dict[str, Any]:
        """Carga la configuración desde config.json si existe."""
        default_config = {
            "host": "localhost",
            "port": 5432,
            "database": "",
            "user": "postgres",
            "password": "",
            "saved": False,
        }
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                default_config.update(saved)
            except (json.JSONDecodeError, OSError):
                pass
        self._config = default_config
        return self._config

    def save_config(
        self,
        host: str,
        port: int,
        database: str,
        user: str,
        password: str,
    ) -> None:
        """Guarda la configuración de conexión en config.json."""
        self._config = {
            "host": host,
            "port": int(port),
            "database": database,
            "user": user,
            "password": password,
            "saved": True,
        }
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(self._config, f, indent=2, ensure_ascii=False)

    @property
    def config(self) -> dict[str, Any]:
        return self._config

    @property
    def is_connected(self) -> bool:
        return self._connection is not None and not self._connection.closed

    # ------------------------------------------------------------------ #
    # Conexión
    # ------------------------------------------------------------------ #
    def connect(self) -> None:
        """Establece la conexión a PostgreSQL."""
        if self.is_connected:
            return

        cfg = self._config
        try:
            self._connection = psycopg2.connect(
                host=cfg.get("host", "localhost"),
                port=int(cfg.get("port", 5432)),
                dbname=cfg.get("database", ""),
                user=cfg.get("user", "postgres"),
                password=cfg.get("password", ""),
                connect_timeout=10,
            )
            self._connection.autocommit = True
        except psycopg2.Error as exc:
            self._connection = None
            raise DatabaseError(f"No se pudo conectar a PostgreSQL: {exc}") from exc

    def disconnect(self) -> None:
        """Cierra la conexión si está abierta."""
        if self._connection is not None and not self._connection.closed:
            self._connection.close()
        self._connection = None

    def test_connection(self) -> tuple[bool, str]:
        """
        Prueba la conexión a la base de datos.

        Returns:
            (True, mensaje_exitoso) o (False, mensaje_error)
        """
        try:
            self.connect()
            with self._connection.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            return True, "Conexión establecida correctamente."
        except DatabaseError as exc:
            return False, str(exc)
        except Exception as exc:  # pragma: no cover - safety net
            return False, f"Error inesperado: {exc}"

    # ------------------------------------------------------------------ #
    # Utilidades internas
    # ------------------------------------------------------------------ #
    @staticmethod
    def _parse_input_list(raw_text: str) -> list[str]:
        """
        Divide un texto multilínea en valores individuales limpios.

        Acepta separadores: saltos de línea, comas, espacios y punto y coma.
        Elimina duplicados y valores vacíos.
        """
        if not raw_text or not raw_text.strip():
            return []

        # Reemplazar todos los separadores por un salto de línea
        cleaned = raw_text.replace(";", "\n").replace(",", "\n").replace(" ", "\n")
        parts = [line.strip() for line in cleaned.splitlines()]
        # Eliminar vacíos y duplicados manteniendo orden
        seen: set[str] = set()
        result: list[str] = []
        for part in parts:
            if part and part not in seen:
                seen.add(part)
                result.append(part)
        return result

    @staticmethod
    def _format_value(value: Any) -> str:
        """Formatea un valor de base de datos para mostrar en la UI."""
        if value is None:
            return "N/A"
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(value, date):
            return value.strftime("%Y-%m-%d")
        return str(value)

    # ------------------------------------------------------------------ #
    # Consulta principal
    # ------------------------------------------------------------------ #
    def search_equipos(
        self,
        seriales: list[str],
        imeis: list[str],
        search_mode: str = "automatico",
    ) -> list[dict[str, Any]]:
        """
        Ejecuta la consulta optimizada con INNER JOINs.

        Args:
            seriales: Lista de seriales de etiqueta a buscar.
            imeis: Lista de IMEIs a buscar.
            search_mode: 'automatico', 'solo_serial' o 'solo_imei'.

        Returns:
            Lista de diccionarios con los campos de RESULT_COLUMNS.
        """
        if not self.is_connected:
            raise DatabaseError("No hay conexión activa a la base de datos.")

        # Construir listas según el modo de búsqueda
        serial_params: list[str] = []
        imei_params: list[str] = []

        if search_mode in ("automatico", "solo_serial"):
            serial_params = seriales
        if search_mode in ("automatico", "solo_imei"):
            imei_params = imeis

        # Si ambas listas están vacías, no hay nada que buscar
        if not serial_params and not imei_params:
            return []

        # Consulta parametrizada con ANY() para máximo rendimiento
        query = """
            SELECT
                e.id_equipo,
                e.serial_etiqueta,
                e.imei,
                m.nombre_marca,
                mo.nombre_modelo,
                l.codigo_lote,
                l.descripcion_original,
                l.fecha_ingreso,
                e.fecha_registro
            FROM equipo e
            INNER JOIN modelo mo ON e.id_modelo = mo.id_modelo
            INNER JOIN marca m ON mo.id_marca = m.id_marca
            INNER JOIN lote l ON e.id_lote = l.id_lote
            WHERE (%s::text[] IS NOT NULL AND e.serial_etiqueta = ANY(%s::text[]))
               OR (%s::text[] IS NOT NULL AND e.imei = ANY(%s::text[]))
        """

        try:
            with self._connection.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    query,
                    (
                        serial_params if serial_params else None,
                        serial_params if serial_params else None,
                        imei_params if imei_params else None,
                        imei_params if imei_params else None,
                    ),
                )
                rows = cur.fetchall()

            # Normalizar fechas y valores nulos
            results: list[dict[str, Any]] = []
            for row in rows:
                normalized: dict[str, Any] = {}
                for col in self.RESULT_COLUMNS:
                    val = row.get(col)
                    normalized[col] = self._format_value(val)
                results.append(normalized)

            return results

        except psycopg2.Error as exc:
            raise DatabaseError(f"Error ejecutando la consulta: {exc}") from exc

    def get_not_found(
        self,
        seriales: list[str],
        imeis: list[str],
        search_mode: str = "automatico",
    ) -> dict[str, list[str]]:
        """
        Devuelve los seriales e IMEIs que NO se encontraron en la base de datos.

        Returns:
            Diccionario con claves 'seriales' y 'imeis' conteniendo listas de strings.
        """
        found = self.search_equipos(seriales, imeis, search_mode)

        found_seriales = {r["serial_etiqueta"] for r in found if r["serial_etiqueta"] != "N/A"}
        found_imeis = {r["imei"] for r in found if r["imei"] != "N/A"}

        not_found_seriales = [s for s in seriales if s not in found_seriales]
        not_found_imeis = [i for i in imeis if i not in found_imeis]

        return {"seriales": not_found_seriales, "imeis": not_found_imeis}
