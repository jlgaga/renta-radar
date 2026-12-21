from pathlib import Path

from src.adapters.base import DeclarationAdapter


def get_adapter(name: str, aliases_path: Path) -> DeclarationAdapter:
    if name == "modelo_100_es":
        from src.adapters.modelo_100_es import Modelo100ES

        return Modelo100ES(aliases_path)
    raise ValueError(f"unknown adapter: {name}")
