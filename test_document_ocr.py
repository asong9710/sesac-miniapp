import importlib.util


def test_missing_ocr_engine_returns_explicit_state(monkeypatch):
    assert importlib.util.find_spec('document_ocr'), 'OCR 어댑터 필요'
    import document_ocr
    monkeypatch.setattr(document_ocr.shutil, 'which', lambda _: None)
    assert document_ocr.ocr_pages(b'pdf', [2])[0]['status'] == 'needs_ocr'


def test_ocr_word_boxes_and_confidence_are_preserved():
    assert importlib.util.find_spec('document_ocr')
    from document_ocr import parse_tsv
    rows = parse_tsv('level\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t2\t3\t4\t45\t300\n')
    assert rows[0]['bbox'] == [1, 2, 4, 6]
    assert rows[0]['confidence'] == 45
