from src.ingestion.diagnose import inspect_file, mask_line
from tests.conftest import SAMPLES


def test_mask_line_hides_words_amounts_and_identifiers():
    out = mask_line("NIF 12345678Z PEREZ Ana [0003] salario 52.340,00 (1.250,00) ejercicio 2024")
    assert out == "W <num>W W w [9999] w <amt> <amt> w 9999"


def test_inspect_output_leaks_nothing_from_sample(adapter):
    out = "\n".join(inspect_file(SAMPLES / "modelo100_2022_synthetic.txt", adapter, max_lines=100))
    for secret in ("00000000T", "PEREZ", "ES91", "Ficticia", "52.340", "Ingresos"):
        assert secret not in out
    assert "header accepted: yes" in out and "casillas the parser extracts: 24" in out


def test_inspect_reports_missing_text(adapter, tmp_path):
    f = tmp_path / "empty.txt"
    f.write_text("  \f ", encoding="utf-8")
    assert any("no extractable text" in line for line in inspect_file(f, adapter))
