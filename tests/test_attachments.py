import sys
from unittest.mock import patch

import pytest
import yaml
from test_references import project
from test_viewer import follow, html, open_viewer

from shacl_py.attachments import attachment_rows
from shacl_py.catalogue import validate_catalogue


def test_native_open_is_scoped_to_the_current_record(tmp_path, monkeypatch):
    pdf = tmp_path / "marked.pdf"
    pdf.write_bytes(b"%PDF-1.7\n")
    (tmp_path / "other.pdf").write_bytes(pdf.read_bytes())
    (tmp_path / "linked.pdf").symlink_to(pdf)
    record = {"attachments": ["marked.pdf", "missing.pdf", "linked.pdf"]}
    monkeypatch.setattr(sys, "platform", "darwin")
    with patch("shacl_py.attachments.subprocess.Popen") as launch:
        rows = attachment_rows(
            tmp_path, [record, record], desktop=True, requested="other.pdf"
        )
        assert [row["available"] for row in rows] == [True, False, False]
        assert [row["action"] for row in rows] == ["Open PDF", "", ""]
        attachment_rows(tmp_path, [record], requested="marked.pdf")
        launch.assert_not_called()
        attachment_rows(
            tmp_path, [record, record], desktop=True, requested="marked.pdf"
        )
        launch.assert_called_once_with(["open", str(pdf)])
        pdf.write_text("not a PDF")
        with pytest.raises(ValueError, match="missing PDF header"):
            attachment_rows(tmp_path, [record], desktop=True, requested="marked.pdf")
        assert launch.call_count == 1


def test_paths_validate_without_local_files(tmp_path):
    graph = {
        "project": {
            "pid": "urn:test:project",
            "title": "Project",
            "attachments": ["references/on-another-computer.pdf"],
        }
    }
    validate_catalogue(graph, tmp_path)
    for path in ["../elsewhere.pdf", ".hidden/file.pdf"]:
        graph["project"]["attachments"] = [path]
        with pytest.raises(ValueError):
            validate_catalogue(graph, tmp_path)


def test_attachment_only_publication_appears_in_existing_reference_list(
    tmp_path, monkeypatch
):
    root = project(tmp_path)
    target = root / "references.yaml"
    target.write_text(
        yaml.safe_dump(
            {
                "publications": [
                    {
                        "pid": "urn:test:local",
                        "title": "Annotated reference",
                        "attachments": ["private.pdf"],
                    }
                ]
            }
        )
    )
    page = open_viewer(root, monkeypatch)
    body = html(page)
    assert "Reference list <small>1</small>" in body
    assert "Papers <small>2</small>" in body
    follow(page, "Annotated reference")
    drawer = html(page).split('class="drawer refdrawer"')[1]
    assert "private.pdf" in drawer and "Unavailable on this computer" in drawer


def test_curated_reference_catalogue_appears_before_any_attachments(
    tmp_path, monkeypatch
):
    root = project(tmp_path)
    target = root / "references.yaml"
    target.write_text(
        "reference_list: true\npublications:\n"
        "- {pid: 'urn:test:curated-ref', title: Curated reference without a file}\n"
    )
    page = open_viewer(root, monkeypatch)
    assert "Reference list <small>1</small>" in html(page)
    follow(page, "Curated reference without a file")
    assert "No datasets linked" in html(page)
