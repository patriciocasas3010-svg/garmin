#!/usr/bin/env python3
"""Carga inicial del "cerebro de recetas" -- lee data/recetas_seed.json
(179 recetas transcritas de los recetarios en PDF que mandó Pato: nombre,
ingredientes con cantidades, preparación, y cuando el libro lo traía
impreso, kcal/porción, tiempo de preparación, etc.) y las inserta en la
tabla `recetas` (ver schema.sql).

Todas entran con estado='borrador' -- ninguna le llega a un paciente
hasta que una nutrióloga la revise y la pase a 'aprobada' (ver
recetas_store.buscar_compatibles(), que solo lee las aprobadas).

Todavía NO trae kcal/proteina_g/carbohidratos_g/grasa_g/fibra_g/sodio_mg
calculados -- eso es un paso aparte (cruce contra USDA FoodData Central
por ingrediente), pendiente de correrse donde sí haya acceso directo a
internet. Si el libro de origen traía la kcal por porción ya impresa, se
guarda tal cual en la columna `kcal`; lo demás queda NULL hasta el
cálculo.

Para correrlo (no se puede desde este sandbox -- no hay acceso a la base
de datos real ni a internet desde aquí):

    DATABASE_URL="postgresql://..." python3 cargar_recetas.py

Es idempotente: si una receta con el mismo nombre + fuente ya existe en
la tabla, se salta (no duplica si se corre dos veces por accidente)."""

import json
import os
from pathlib import Path

import sqlalchemy

import db

SEED_PATH = Path(__file__).parent / "data" / "recetas_seed.json"


def _ingredientes_jsonb(ingredientes: list[str]) -> list[str]:
    """La columna espera [{"item":..., "cantidad":...}, ...] (ver
    schema.sql) pero el texto fuente trae cantidad e ingrediente ya
    mezclados en una sola cadena (ej. "1/2 taza de espinaca") -- separar
    eso en número+unidad+item de verdad arriesga inventar datos que no
    estaban impresos. Mientras no se haga ese parseo con cuidado (lo más
    natural es hacerlo junto con el cruce contra USDA, que de todos modos
    necesita identificar cantidad+unidad por ingrediente), se guarda cada
    renglón tal como se transcribió, como una simple lista de texto --
    sigue siendo JSONB válido y es lo más fácil de leer para un humano o
    para Claude mientras tanto."""
    return list(ingredientes)


def _fila(receta: dict) -> dict:
    return {
        "nombre": receta["nombre"],
        "ingredientes": json.dumps(_ingredientes_jsonb(receta.get("ingredientes", [])), ensure_ascii=False),
        "preparacion": receta.get("preparacion"),
        "kcal": receta.get("kcal_porcion"),
        "tiempo_prep_min": receta.get("tiempo_prep_min"),
        "dificultad": receta.get("dificultad"),
        "tipo_comida": receta.get("tipo_comida"),
        "fuente": receta.get("fuente"),
    }


def cargar(engine: sqlalchemy.engine.Engine, recetas: list[dict]) -> tuple[int, int]:
    insertadas, saltadas = 0, 0
    with engine.begin() as conn:
        for receta in recetas:
            existe = conn.execute(
                sqlalchemy.text("SELECT 1 FROM recetas WHERE nombre = :nombre AND fuente = :fuente"),
                {"nombre": receta["nombre"], "fuente": receta.get("fuente")},
            ).first()
            if existe:
                saltadas += 1
                continue
            conn.execute(
                sqlalchemy.text("""
                    INSERT INTO recetas
                        (nombre, ingredientes, preparacion, kcal, tiempo_prep_min, dificultad, tipo_comida, fuente, estado)
                    VALUES
                        (:nombre, :ingredientes, :preparacion, :kcal, :tiempo_prep_min, :dificultad, :tipo_comida, :fuente, 'borrador')
                """),
                _fila(receta),
            )
            insertadas += 1
    return insertadas, saltadas


def main() -> None:
    recetas = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    engine = db.crear_engine(os.environ["DATABASE_URL"])
    insertadas, saltadas = cargar(engine, recetas)
    print(f"Listo: {insertadas} recetas insertadas como 'borrador', {saltadas} ya existían (saltadas).")
    if saltadas == len(recetas):
        print("(Si vuelves a correr este script sin cambios en el JSON, no pasa nada -- es idempotente.)")


if __name__ == "__main__":
    main()
