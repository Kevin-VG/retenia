"""Historial local de evaluaciones (SQLite en la carpeta de datos del usuario)."""
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app import __version__, rutas

ESQUEMA = """
CREATE TABLE IF NOT EXISTS escaneos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha       TEXT    NOT NULL,              -- ISO 8601, hora local (única para el escaneo)
    archivo     TEXT    NOT NULL DEFAULT '',
    app_version TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS evaluaciones (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha         TEXT    NOT NULL,              -- ISO 8601, hora local
    estudiante_id TEXT    NOT NULL DEFAULT '',
    nombre        TEXT    NOT NULL DEFAULT '',
    origen        TEXT    NOT NULL CHECK (origen IN ('individual', 'lote')),
    probabilidad  REAL    NOT NULL,
    semaforo      TEXT    NOT NULL CHECK (semaforo IN ('Rojo', 'Amarillo', 'Verde')),
    umbral        REAL    NOT NULL,
    perfil_json   TEXT    NOT NULL,              -- 36 variables usadas por el modelo
    entradas_json TEXT    NOT NULL,              -- variables ingresadas por el usuario
    notas         TEXT    NOT NULL DEFAULT '',
    app_version   TEXT    NOT NULL,
    escaneo_id    INTEGER REFERENCES escaneos(id) ON DELETE CASCADE,
    archivo       TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_eval_estudiante ON evaluaciones (estudiante_id);
CREATE INDEX IF NOT EXISTS idx_eval_fecha ON evaluaciones (fecha);
CREATE INDEX IF NOT EXISTS idx_escaneos_fecha ON escaneos (fecha);
"""


@dataclass
class Escaneo:
    id: int
    fecha: str
    archivo: str
    total: int
    rojos: int
    amarillos: int
    verdes: int
    app_version: str


@dataclass
class Registro:
    id: int
    fecha: str
    estudiante_id: str
    nombre: str
    origen: str
    probabilidad: float
    semaforo: str
    umbral: float
    perfil: dict
    entradas: dict
    notas: str
    app_version: str
    escaneo_id: int | None = None
    archivo: str = ""


def _extraer_archivo_de_notas(notas: str) -> tuple[str, str]:
    """Separa el prefijo legado «Archivo: nombre.xlsx» de las notas reales."""
    texto = (notas or "").strip()
    if not texto.startswith("Archivo: "):
        return "", notas or ""
    resto = texto[len("Archivo: "):]
    if " · " in resto:
        archivo, notas_limpias = resto.split(" · ", 1)
        return archivo.strip(), notas_limpias.strip()
    return resto.strip(), ""


class Historial:
    def __init__(self, ruta: Path | None = None):
        self.ruta = Path(ruta) if ruta else rutas.carpeta_datos() / "historial.db"
        with closing(self._conectar()) as con, con:
            con.executescript(ESQUEMA)
            self._migrar(con)

    def _conectar(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.ruta)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    def _migrar(self, con: sqlite3.Connection) -> None:
        cols = {r["name"] for r in con.execute("PRAGMA table_info(evaluaciones)")}
        if "escaneo_id" not in cols:
            con.execute("ALTER TABLE evaluaciones ADD COLUMN escaneo_id INTEGER REFERENCES escaneos(id) ON DELETE CASCADE")
        if "archivo" not in cols:
            con.execute("ALTER TABLE evaluaciones ADD COLUMN archivo TEXT NOT NULL DEFAULT ''")
        con.execute("CREATE INDEX IF NOT EXISTS idx_eval_escaneo ON evaluaciones (escaneo_id)")

        # Agrupar evaluaciones de lote legadas (sin escaneo_id) en escaneos separados
        huerfanas = con.execute(
            "SELECT id, fecha, notas, archivo, app_version FROM evaluaciones "
            "WHERE origen = 'lote' AND escaneo_id IS NULL ORDER BY id ASC"
        ).fetchall()
        if not huerfanas:
            return
        grupos: dict[tuple[str, str], int] = {}
        for fila in huerfanas:
            archivo = (fila["archivo"] or "").strip()
            notas = fila["notas"] or ""
            if not archivo:
                archivo, notas = _extraer_archivo_de_notas(notas)
            clave = (archivo, (fila["fecha"] or "")[:16])
            escaneo_id = grupos.get(clave)
            if escaneo_id is None:
                cur = con.execute(
                    "INSERT INTO escaneos (fecha, archivo, app_version) VALUES (?, ?, ?)",
                    (fila["fecha"], archivo, fila["app_version"] or __version__),
                )
                escaneo_id = int(cur.lastrowid)
                grupos[clave] = escaneo_id
            con.execute(
                "UPDATE evaluaciones SET escaneo_id = ?, archivo = ?, notas = ? WHERE id = ?",
                (escaneo_id, archivo, notas, fila["id"]),
            )

    @staticmethod
    def _fila(estudiante_id, nombre, origen, probabilidad, semaforo, umbral, perfil, entradas, notas,
              fecha=None, escaneo_id=None, archivo=""):
        return (
            fecha or datetime.now().isoformat(timespec="seconds"),
            str(estudiante_id or "").strip(),
            str(nombre or "").strip(),
            origen,
            float(probabilidad),
            semaforo,
            float(umbral),
            json.dumps({k: float(v) for k, v in perfil.items()}),
            json.dumps({k: float(v) for k, v in entradas.items()}),
            notas or "",
            __version__,
            escaneo_id,
            str(archivo or "").strip(),
        )

    _INSERT = """INSERT INTO evaluaciones (fecha, estudiante_id, nombre, origen, probabilidad,
                 semaforo, umbral, perfil_json, entradas_json, notas, app_version, escaneo_id, archivo)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""

    def guardar(self, *, estudiante_id, nombre, origen, probabilidad, semaforo, umbral,
                perfil, entradas, notas="", escaneo_id=None, archivo="") -> int:
        with closing(self._conectar()) as con, con:
            cur = con.execute(self._INSERT, self._fila(
                estudiante_id, nombre, origen, probabilidad, semaforo, umbral, perfil, entradas, notas,
                escaneo_id=escaneo_id, archivo=archivo,
            ))
            return int(cur.lastrowid)

    def guardar_lote(self, filas: list[dict], archivo: str = "") -> int:
        """Guarda un escaneo (lote) como una parte separada en una transacción."""
        if not filas:
            return 0
        fecha = datetime.now().isoformat(timespec="seconds")
        nombre_archivo = str(archivo or filas[0].get("archivo", "") or "").strip()
        if not nombre_archivo:
            nombre_archivo, _ = _extraer_archivo_de_notas(filas[0].get("notas", ""))
        with closing(self._conectar()) as con, con:
            cur = con.execute(
                "INSERT INTO escaneos (fecha, archivo, app_version) VALUES (?, ?, ?)",
                (fecha, nombre_archivo, __version__),
            )
            escaneo_id = int(cur.lastrowid)
            valores = []
            for f in filas:
                arch_fila = str(f.get("archivo") or nombre_archivo).strip()
                notas_fila = f.get("notas", "")
                if notas_fila.startswith("Archivo: "):
                    _, notas_fila = _extraer_archivo_de_notas(notas_fila)
                valores.append(self._fila(
                    f.get("estudiante_id"), f.get("nombre", ""), "lote", f["probabilidad"],
                    f["semaforo"], f["umbral"], f["perfil"], f["perfil"], notas_fila,
                    fecha=fecha, escaneo_id=escaneo_id, archivo=arch_fila,
                ))
            con.executemany(self._INSERT, valores)
        return len(valores)

    def listar_escaneos(self) -> list[Escaneo]:
        """Devuelve los escaneos guardados (del más reciente al más antiguo) con sus conteos."""
        sql = """
        SELECT e.id, e.fecha, e.archivo, e.app_version,
               COUNT(ev.id) AS total,
               SUM(CASE WHEN ev.semaforo = 'Rojo' THEN 1 ELSE 0 END) AS rojos,
               SUM(CASE WHEN ev.semaforo = 'Amarillo' THEN 1 ELSE 0 END) AS amarillos,
               SUM(CASE WHEN ev.semaforo = 'Verde' THEN 1 ELSE 0 END) AS verdes
        FROM escaneos e
        JOIN evaluaciones ev ON ev.escaneo_id = e.id
        GROUP BY e.id
        ORDER BY e.fecha DESC, e.id DESC
        """
        with closing(self._conectar()) as con:
            return [
                Escaneo(
                    id=int(r["id"]), fecha=r["fecha"], archivo=r["archivo"],
                    total=int(r["total"]), rojos=int(r["rojos"] or 0),
                    amarillos=int(r["amarillos"] or 0), verdes=int(r["verdes"] or 0),
                    app_version=r["app_version"],
                )
                for r in con.execute(sql)
            ]

    def contar_individuales(self) -> int:
        with closing(self._conectar()) as con:
            return int(con.execute("SELECT COUNT(*) FROM evaluaciones WHERE origen = 'individual'").fetchone()[0])

    def buscar(self, texto: str = "", semaforo: str | None = None, origen: str | None = None,
               desde: str | None = None, escaneo_id: int | None = None, limite: int = 5000) -> list[Registro]:
        """Filtra por texto (ID, nombre, archivo, notas), nivel, origen, escaneo y fecha mínima."""
        sql = "SELECT * FROM evaluaciones WHERE 1=1"
        params: list = []
        if escaneo_id is not None:
            sql += " AND escaneo_id = ?"
            params.append(int(escaneo_id))
        if desde:
            sql += " AND fecha >= ?"
            params.append(desde)
        if texto.strip():
            sql += " AND (estudiante_id LIKE ? OR nombre LIKE ? OR notas LIKE ? OR archivo LIKE ?)"
            patron = f"%{texto.strip()}%"
            params += [patron, patron, patron, patron]
        if semaforo:
            sql += " AND semaforo = ?"
            params.append(semaforo)
        if origen:
            sql += " AND origen = ?"
            params.append(origen)
        sql += " ORDER BY fecha DESC, probabilidad DESC, id DESC LIMIT ?"
        params.append(limite)
        with closing(self._conectar()) as con:
            return [self._registro(r) for r in con.execute(sql, params)]

    def fecha_archivo_guardado(self, nombre_archivo: str) -> str | None:
        """Fecha del último guardado de un archivo de evaluación (None si nunca se guardó)."""
        with closing(self._conectar()) as con:
            fila = con.execute(
                "SELECT MAX(fecha) FROM escaneos WHERE archivo = ? "
                "AND EXISTS (SELECT 1 FROM evaluaciones WHERE escaneo_id = escaneos.id)",
                (nombre_archivo,),
            ).fetchone()
            if fila and fila[0]:
                return fila[0]
            fila = con.execute(
                "SELECT MAX(fecha) FROM evaluaciones WHERE origen = 'lote' AND "
                "(archivo = ? OR notas = ? OR notas LIKE ?)",
                (nombre_archivo, f"Archivo: {nombre_archivo}", f"Archivo: {nombre_archivo} · %"),
            ).fetchone()
        return fila[0] if fila and fila[0] else None

    def obtener(self, registro_id: int) -> Registro | None:
        with closing(self._conectar()) as con:
            fila = con.execute("SELECT * FROM evaluaciones WHERE id = ?", (registro_id,)).fetchone()
        return self._registro(fila) if fila else None

    def actualizar_notas(self, registro_id: int, notas: str) -> None:
        with closing(self._conectar()) as con, con:
            con.execute("UPDATE evaluaciones SET notas = ? WHERE id = ?", (notas, registro_id))

    def eliminar(self, ids: list[int]) -> int:
        if not ids:
            return 0
        marcas = ",".join("?" * len(ids))
        with closing(self._conectar()) as con, con:
            eliminadas = con.execute(f"DELETE FROM evaluaciones WHERE id IN ({marcas})", ids).rowcount
            con.execute(
                "DELETE FROM escaneos WHERE id NOT IN "
                "(SELECT DISTINCT escaneo_id FROM evaluaciones WHERE escaneo_id IS NOT NULL)"
            )
            return eliminadas

    def eliminar_escaneo(self, escaneo_id: int) -> int:
        """Elimina un escaneo completo y todas sus evaluaciones."""
        with closing(self._conectar()) as con, con:
            eliminadas = con.execute("DELETE FROM evaluaciones WHERE escaneo_id = ?", (int(escaneo_id),)).rowcount
            con.execute("DELETE FROM escaneos WHERE id = ?", (int(escaneo_id),))
            return eliminadas

    def contar(self) -> int:
        with closing(self._conectar()) as con:
            return int(con.execute("SELECT COUNT(*) FROM evaluaciones").fetchone()[0])

    @staticmethod
    def _registro(r: sqlite3.Row) -> Registro:
        return Registro(
            id=r["id"], fecha=r["fecha"], estudiante_id=r["estudiante_id"], nombre=r["nombre"],
            origen=r["origen"], probabilidad=r["probabilidad"], semaforo=r["semaforo"],
            umbral=r["umbral"], perfil=json.loads(r["perfil_json"]),
            entradas=json.loads(r["entradas_json"]), notas=r["notas"], app_version=r["app_version"],
            escaneo_id=r["escaneo_id"], archivo=r["archivo"] or "",
        )
