import shutil
from pathlib import Path

import yaml

from shacl_py.cli import main
from shacl_py.graph import record_graph
from shacl_py.project import CONFIG, load_project
from shacl_py.records import load_records

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/equipment-inventory"


def test_project_template_selection_and_inheritance(tmp_path):
    root = tmp_path / "inventory"
    shutil.copytree(EXAMPLE, root)
    config = root / CONFIG
    config.write_text("# local branding\napp_name: My stockroom\n")
    (root / "shop.yaml").write_text(
        "extends: inventory.yaml\nhome: collection/manuals\n"
        "collections: {manuals: {title: Guides}}\n"
    )
    command = ["setup", str(root), "--project-template", "shop.yaml"]
    assert main(command) == 0
    before = config.read_text()
    assert "# local branding" in before and "app_name: My stockroom" in before
    assert main(command) == 0 and config.read_text() == before
    project = load_project(root)
    assert project.collections["manuals"]["data"] == "records.yaml"
    assert project.collections["manuals"]["title"] == "Guides"
    assert project.home == "collection/manuals"
    assert main(["integration", "zotero", "--project", str(root), "--dry-run"]) == 1
    (root / "cycle.yaml").write_text("extends: cycle.yaml\n")
    assert main(["setup", str(root), "--project-template", "cycle.yaml"]) == 1
    assert config.read_text() == before


def test_generic_links_use_typed_ids_in_pages_graph_and_validation(tmp_path, capsys):
    root = tmp_path / "inventory"
    shutil.copytree(EXAMPLE, root)
    data = root / "records.yaml"
    data.write_text(data.read_text().replace("guide-01", "meter-01"))
    # Unregistered files can follow any format in a generic project.
    (root / "metadata.yaml").write_text("not a research catalogue")
    project = load_project(root)
    records, errors = load_records(root, project=project)
    assert not errors and len(records) == 2
    graph = record_graph([], None, project=project)
    assert [(a.kind, p, b.kind) for a, p, b in graph.edges] == [
        ("Instrument", "Documented by", "Manual")
    ]
    first, label, second = graph.edges[0]
    assert first.route != second.route
    assert [(p, r.route) for p, r in project.index.links_for(first.route)] == [
        (label, second.route)
    ]
    assert [(p, r.route) for p, r in project.index.links_for(second.route)] == [
        ("Documents", first.route)
    ]
    assert main(["validate", str(data)]) == 0
    data.write_text(data.read_text().replace("[meter-01]", "[missing]"))
    for path in (root, data):
        assert main(["validate", str(path)]) == 1
        assert (
            "instruments[meter-01].manuals: unknown manuals 'missing'"
            in capsys.readouterr().err
        )


def test_collection_relationship_to_research_paper(tmp_path, capsys):
    (tmp_path / ".shacl-py").mkdir()
    (tmp_path / CONFIG).write_text(
        "template: research\n"
        "collections: {tools: {schema: tools.json, data: tools.yaml}}\n"
        "graph_types: {tools: Instrument}\n"
        "relationships: [{from: tools, field: citations, value: id, label_from: role, to: research.publications, label: Cites}]\n"
    )
    (tmp_path / "tools.json").write_text('{"type":"array"}')
    tools = tmp_path / "tools.yaml"
    tools.write_text(
        "- {id: 1, name: Caliper, citations: [{id: 'urn:p', role: cites}]}\n"
    )
    (tmp_path / "metadata.yaml").write_text(
        "catalogue:\n  project: {pid: 'urn:project'}\n  publications: [{pid: 'urn:p', title: Manual}]\n"
    )
    project = load_project(tmp_path)
    _, errors = load_records(tmp_path, project=project)
    assert not errors
    [(origin, label, target)] = project.index.edges
    assert (origin.identifier, label, target.route) == (
        "1",
        "Cites",
        {"record": "metadata.yaml", "entry": "urn:p"},
    )
    assert main(["validate", str(tools)]) == 0
    assert main(["validate", str(tmp_path / "metadata.yaml")]) == 0
    data = yaml.safe_load(tools.read_text())
    data[0]["citations"][0]["id"] = "urn:missing"
    tools.write_text(yaml.safe_dump(data))
    assert main(["validate", str(tmp_path)]) == 1
    assert "unknown research.publications 'urn:missing'" in capsys.readouterr().err
