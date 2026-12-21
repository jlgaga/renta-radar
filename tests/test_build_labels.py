import importlib.util

from src.config import ROOT

_spec = importlib.util.spec_from_file_location("build_labels", ROOT / "scripts" / "build_casilla_labels.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


def test_name_survives_stray_bracket_in_the_formula(tmp_path):
    f = tmp_path / "d.properties"
    f.write_text("K=[/a/K][N102][0670][Resultado de la declaración ( [0610] - [0611] + [[0613] )]\n",
                 encoding="utf-8")
    assert build.names_for(f) == {"0670": "Resultado de la declaración"}


def test_average_rate_names_say_which_base(tmp_path):
    f = tmp_path / "d.properties"
    f.write_text("".join(
        f"K{box}=[/a/K][P102][{box}][Tipos medios de gravamen ( [{box}] = [0540] x 100 / [{base}] ); "
        f"( [1] = [2] x 100 / [{base}] ): Parte estatal]\n" for box, base in (("0534", "0505"), ("0542", "0510"))),
        encoding="utf-8")
    assert build.names_for(f) == {"0534": "Tipos medios de gravamen, base general: Parte estatal",
                                  "0542": "Tipos medios de gravamen, base del ahorro: Parte estatal"}
