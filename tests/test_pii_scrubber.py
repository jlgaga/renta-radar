from src.ingestion.indexer import build_chunks
from src.ingestion.pdf_extractor import extract_pages
from src.ingestion.pii_scrubber import format_receipt, redaction_receipt, scrub
from tests.conftest import SAMPLES

CASES = {
    "NIF": "NIF: 12345678Z",
    "NIE": "NIE X1234567L",
    "IBAN": "IBAN ES91 2100 0418 4502 0005 1332",
    "ACCOUNT": "cuenta 2100 0418 45 0200051332",
    "EMAIL": "contacto ana@example.com",
    "PHONE": "tel 600 123 456",
    "ADDRESS": "vive en Calle Ficticia 12, 28000 Madrid",
    "NAME": "Apellidos y nombre: PEREZ MUESTRA, ANA",
}


def test_each_entity_type_is_masked():
    for label, text in CASES.items():
        r = scrub(text)
        assert r.counts.get(label, 0) >= 1, (label, r.text)
        assert f"[{label}_1]" in r.text


def test_iban_not_double_counted_as_account():
    r = scrub("ES91 2100 0418 4502 0005 1332")
    assert r.counts == {"IBAN": 1}


def test_same_value_same_placeholder_and_amounts_untouched():
    r = scrub("NIF 12345678Z y de nuevo 12345678Z; importe 52.340,00 casilla [0003]")
    assert r.text.count("[NIF_1]") == 2 and "[NIF_2]" not in r.text
    assert "52.340,00" in r.text and "[0003]" in r.text


def test_sample_chunks_contain_no_pii():
    pages = extract_pages(SAMPLES / "modelo100_2022_synthetic.txt")
    chunks, masked = build_chunks(pages, 2022, "f.txt", "sha", 1200)
    blob = "\n".join(c.text for c in chunks)
    for secret in ("00000000T", "ES91", "PEREZ MUESTRA", "Calle Ficticia", "600 000 000"):
        assert secret not in blob
    assert masked >= 4


def test_receipt_summarises_scope():
    msgs = [{"role": "user", "content": "hola"}]
    rc = redaction_receipt(msgs, "public-free (gemini)", {"NIF": 2})
    txt = format_receipt(rc)
    assert rc["total_masked"] == 2 and "NIF×2" in txt and "REDACTION RECEIPT" in txt
    assert "preview" in format_receipt(rc, preview=True)


def test_identifiers_are_masked_in_any_case_and_with_separators():
    for label, text in (("NIF", "mi nif es 12345678z"), ("NIF", "12345678-Z"), ("NIF", "12.345.678-Z"),
                        ("NIE", "x-1234567-l"), ("IBAN", "es91 2100 0418 4502 0005 1332"),
                        ("IBAN", "ES91-2100-0418-4502-0005-1332")):
        r = scrub(text)
        assert r.counts == {label: 1}, (text, r.counts, r.text)


def test_wider_patterns_leave_amounts_years_and_boxes_alone():
    text = "importe 12.345.678,90 y 52340.00; años 2012-2025; casilla 0003; en 2024 y 2025"
    assert scrub(text).text == text


def test_receipt_says_amounts_are_sent():
    scope = redaction_receipt([], "public-free (gemini)", {})["scope"]
    assert "amounts" in scope and "no PII identifiers" not in scope
