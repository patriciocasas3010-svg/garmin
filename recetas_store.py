"""Biblioteca de recetas de AURA (tabla "recetas", ver schema.sql) --
antes de pedirle a Claude que invente "ideas de alimentos" desde cero,
ai_analisis.py primero busca aquí recetas ya aprobadas que le queden al
perfil del paciente, y se las pasa como opciones reales. Claude elige y
adapta de esa lista primero; solo complementa con su propio conocimiento
si la biblioteca no tiene nada que aplique -- así el "cerebro de
recetas" vive en nuestra base, no solo en lo que el modelo ya sabía.

_tags_desde_perfil() es una primera versión de mapear el enfoque/condición
del paciente a tags de receta -- ajustar esta lógica en cuanto haya
recetas reales etiquetadas y se vea qué combinaciones hacen falta de
verdad.

listar_todas() / guardar_revision() / eliminar() son para la pantalla de
administración (ver la pestaña "Recetas" en dashboard_pacientes.py) --
donde una nutrióloga revisa cada receta en 'borrador' (transcritas de los
recetarios en PDF, sin tags ni macros todavía), le asigna tags y la pasa
a 'aprobada' -- solo entonces buscar_compatibles() empieza a ofrecerla."""

from datetime import date

import sqlalchemy


def _tags_desde_perfil(enfoque: str | None, condicion_metabolica: str | None, glp1_molecula: str | None) -> list[str]:
    tags: list[str] = []
    e = (enfoque or "").lower()
    if "pérdida de peso" in e or "perdida de peso" in e:
        tags += ["perdida_peso", "bajo_en_calorias"]
    elif "ganancia muscular" in e:
        tags += ["ganancia_muscular", "alto_en_proteina"]
    elif "rendimiento deportivo" in e or "atleta" in e:
        tags += ["rendimiento", "alto_en_proteina", "pre_entreno"]
    elif "condición médica" in e or "condicion medica" in e:
        tags += ["condicion_medica"]
    elif "mantenimiento" in e:
        tags += ["mantenimiento"]

    cm = (condicion_metabolica or "").lower()
    if "diabetes" in cm or "prediabetes" in cm:
        tags.append("diabetes")

    if glp1_molecula and glp1_molecula != "No usa":
        tags.append("glp1")

    return tags


def buscar_compatibles(
    engine: sqlalchemy.engine.Engine, enfoque: str | None, condicion_metabolica: str | None = None,
    glp1_molecula: str | None = None, limit: int = 15,
) -> list[dict]:
    """Recetas aprobadas cuyos tags_clinicos/tags_deportivos/tags_conductuales
    se traslapan con lo que sugiere el perfil del paciente -- solo
    recetas con estado='aprobada' (nunca una en borrador, sin revisar
    por un nutriólogo, le llega a un paciente). Lista vacía si la
    biblioteca todavía no tiene nada que aplique (o está vacía) -- no es
    un error, ai_analisis.py ya sabe seguir sin ella."""
    tags = _tags_desde_perfil(enfoque, condicion_metabolica, glp1_molecula)
    if not tags:
        return []
    with engine.connect() as conn:
        filas = conn.execute(
            sqlalchemy.text("""
                SELECT id, nombre, ingredientes, kcal, proteina_g, carbohidratos_g, grasa_g, tipo_comida,
                       cocina, tags_clinicos, tags_deportivos, tags_conductuales, tags_culturales, sustituciones
                FROM recetas
                WHERE estado = 'aprobada'
                  AND (tags_clinicos && :tags OR tags_deportivos && :tags OR tags_conductuales && :tags)
                LIMIT :limit
            """),
            {"tags": tags, "limit": limit},
        ).all()
    columnas = [
        "id", "nombre", "ingredientes", "kcal", "proteina_g", "carbohidratos_g", "grasa_g", "tipo_comida",
        "cocina", "tags_clinicos", "tags_deportivos", "tags_conductuales", "tags_culturales", "sustituciones",
    ]
    return [dict(zip(columnas, fila)) for fila in filas]


_COLUMNAS_ADMIN = [
    "id", "nombre", "ingredientes", "preparacion", "kcal", "proteina_g", "carbohidratos_g", "grasa_g",
    "fibra_g", "sodio_mg", "tiempo_prep_min", "dificultad", "costo_aprox", "tipo_comida", "cocina",
    "tags_clinicos", "tags_deportivos", "tags_conductuales", "tags_culturales", "fuente", "estado",
    "fecha_revision",
]


def listar_todas(
    engine: sqlalchemy.engine.Engine, estado: str | None = None, busqueda: str | None = None,
) -> list[dict]:
    """Para la pantalla de administración -- a diferencia de
    buscar_compatibles(), aquí sí se incluyen las recetas en 'borrador'
    (son justo las que hay que revisar). estado=None trae todas; pasa
    'borrador' o 'aprobada' para filtrar. busqueda filtra por nombre
    (case-insensitive, substring)."""
    condiciones = []
    parametros: dict = {}
    if estado:
        condiciones.append("estado = :estado")
        parametros["estado"] = estado
    if busqueda and busqueda.strip():
        condiciones.append("nombre ILIKE :busqueda")
        parametros["busqueda"] = f"%{busqueda.strip()}%"
    where = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""
    with engine.connect() as conn:
        filas = conn.execute(
            sqlalchemy.text(f"SELECT {', '.join(_COLUMNAS_ADMIN)} FROM recetas {where} ORDER BY nombre"),
            parametros,
        ).all()
    return [dict(zip(_COLUMNAS_ADMIN, fila)) for fila in filas]


def contar_por_estado(engine: sqlalchemy.engine.Engine) -> dict[str, int]:
    with engine.connect() as conn:
        filas = conn.execute(
            sqlalchemy.text("SELECT estado, COUNT(*) FROM recetas GROUP BY estado"),
        ).all()
    return {estado: total for estado, total in filas}


def guardar_revision(
    engine: sqlalchemy.engine.Engine, receta_id: int, campos: dict, aprobar: bool,
) -> None:
    """Guarda los campos que la nutrióloga haya ajustado en la pantalla
    de revisión (tags, cocina, costo_aprox, dificultad) -- si aprobar es
    True, además pasa estado a 'aprobada' y pone fecha_revision = hoy
    (desde ese momento buscar_compatibles() ya puede ofrecerla)."""
    campos = dict(campos)
    if aprobar:
        campos["estado"] = "aprobada"
        campos["fecha_revision"] = date.today()
    asignaciones = ", ".join(f"{columna} = :{columna}" for columna in campos)
    with engine.begin() as conn:
        conn.execute(
            sqlalchemy.text(f"UPDATE recetas SET {asignaciones} WHERE id = :id"),
            {**campos, "id": receta_id},
        )


def eliminar(engine: sqlalchemy.engine.Engine, receta_id: int) -> None:
    """Para recetas rotas (ej. con el modo de preparación copiado por
    error de otra receta en el PDF original) o duplicados que se cuelen
    -- borrado definitivo, no hay papelera."""
    with engine.begin() as conn:
        conn.execute(sqlalchemy.text("DELETE FROM recetas WHERE id = :id"), {"id": receta_id})
