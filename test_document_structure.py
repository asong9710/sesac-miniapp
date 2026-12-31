import document_sources


def test_hwpx_preserves_paragraphs_and_table_cells():
    import io, zipfile
    assert hasattr(document_sources, 'parse_attachment'), '공통 첨부 파서 필요'
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as z:
        z.writestr('Contents/section0.xml', '<s><p><t>소득 기준</t></p><tbl><tr><tc><p><t>300만원</t></p></tc></tr></tbl></s>')
    result = document_sources.parse_attachment(stream.getvalue(), 'a', 'application/hwpx', '')
    assert '300만원' in result['pages'][0]['text']
    assert result['pages'][0]['location_kind'] == 'section'
