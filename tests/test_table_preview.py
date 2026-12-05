from shacl_py import table_preview as preview


def test_table_handles_quoted_tsv_links_and_constant_columns(tmp_path):
    path = tmp_path / "example.tsv"
    path.write_text(
        'note\tunit\tvalue\tempty\n"line\none"\tmm\t-1.2\t\n"a\tb"\tmm\t2e3\t\n'
    )
    table = preview.table_preview(path, tmp_path)
    assert table["rows"][0][0] == "line\none"
    assert table["rows"][1][0] == "a\tb"
    assert table["columns"][1].constant and table["columns"][2].numeric
    assert table["columns"][3].empty
    assert preview.cell_url("doi", "10.1234/abc") == "https://doi.org/10.1234/abc"
    assert preview.cell_url("url", "javascript:void(0)") is None


def test_truncated_preview_discards_partial_record(tmp_path, monkeypatch):
    path = tmp_path / "table.csv"
    path.write_text('s,n\na,1\n"hello\nworld",2\n')
    monkeypatch.setattr(preview, "BYTE_LIMIT", 15)
    table = preview.table_preview(path, tmp_path)
    assert table["partial"] and table["rows"] == [["a", "1"]]
    monkeypatch.setattr(preview, "BYTE_LIMIT", 100)
    monkeypatch.setattr(preview, "ROW_LIMIT", 1)
    assert preview.table_preview(path, tmp_path)["partial"]
