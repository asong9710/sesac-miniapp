"""텍스트 손상 페이지에 한정한 로컬 OCR. 원문 좌표와 불확실성을 보존한다."""
import csv
import io
import shutil
import subprocess
import tempfile
from pathlib import Path


def parse_tsv(text):
    words = []
    for row in csv.DictReader(io.StringIO(text), delimiter='\t'):
        if row.get('level') != '5' or not row.get('text', '').strip():
            continue
        left, top, width, height = (int(row[k]) for k in ('left', 'top', 'width', 'height'))
        words.append({'text': row['text'], 'bbox': [left, top, left + width, top + height],
                      'confidence': float(row['conf'])})
    return words


def needs_ocr(text):
    return not text.strip() or '\ufffd' in text or '(cid:' in text


def ocr_pages(data: bytes, page_numbers: list[int]) -> list[dict]:
    engine = shutil.which('tesseract')
    if not engine:
        return [{'pdf_page': n, 'status': 'needs_ocr', 'text': '', 'words': [], 'reason': '한국어 OCR 엔진 미설치'} for n in page_numbers]
    import pdfplumber
    results = []
    with pdfplumber.open(io.BytesIO(data)) as pdf, tempfile.TemporaryDirectory() as folder:
        for number in page_numbers:
            try:
                path = Path(folder) / f'{number}.png'
                pdf.pages[number - 1].to_image(resolution=200).original.save(path)
                result = subprocess.run([engine, str(path), '-', '-l', 'kor+eng', 'tsv'], capture_output=True, text=True, timeout=90)
                if result.returncode:
                    raise ValueError('한국어 OCR 실행 실패')
                words = parse_tsv(result.stdout)
                results.append({'pdf_page': number, 'status': 'needs_review', 'text': ' '.join(w['text'] for w in words),
                                'words': words, 'resolution': 200, 'reason': 'OCR 숫자·단위 원문 대조 필요'})
            except (ValueError, OSError, subprocess.TimeoutExpired):
                results.append({'pdf_page': number, 'status': 'needs_ocr', 'text': '', 'words': [], 'reason': '페이지 OCR 처리 실패'})
    return results
