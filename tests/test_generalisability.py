"""Cross-adapter regression tests for project identity, validation and navigation."""

import json
import re
from importlib.resources import files
from urllib.parse import unquote_plus

import pytest
import yaml
from streamlit.testing.v1 import AppTest

from shacl_py.browser import dataset_keys, items_from, publication_key
from shacl_py.cli import main
from shacl_py.collection import Collection
from shacl_py.collection_view import detail_view
from shacl_py.compartment_graph import research_graph
from shacl_py.graph import record_graph
from shacl_py.navigation import url
from shacl_py.project import CONFIG, load_project
from shacl_py.records import load_records
from shacl_py.term_browser import BrowserIndex
from shacl_py.terms import TermIndex


def configure(root, settings):
    path = root / CONFIG
    path.parent.mkdir(exist_ok=True)
    path.write_text(settings)
    (root / "list.json").write_text('{"type":"array"}')


def read(root):
    project = load_project(root)
    records, errors = load_records(root, project=project)
    assert not errors, errors
    return project, records


def network(root, *, everything=False):
    project, records = read(root)
    items = list(items_from(records, root))
    papers = [i for i in items if i.is_publication]
    datasets = [i for i in items if i.is_dataset]
    keys = dataset_keys(papers, datasets)

    def key_for(item):
        return keys[item] if item.is_dataset else publication_key(item)

    graph = record_graph(items, key_for, project=project)
    if everything:
        groups = [r for r in records if isinstance(r, Collection)]
        terms = TermIndex(papers + datasets, key_for)
        index = BrowserIndex(papers + datasets, key_for, terms, groups, {})
        graph = research_graph(index, graph, "everything", False, "")
    return {(a.label, p, b.label) for a, p, b in graph.edges}


def test_generic_library_control(tmp_path):
    """ID reuse across collections, nested object references, custom labels."""
    configure(
        tmp_path,
        """template: generic
collections:
  books: {data: books.yaml, schema: list.json, label_field: title}
  authors: {data: authors.yaml, schema: list.json, id_field: code}
relationships:
  - {from: books, field: credits.people, value: code, to: authors, label: By}
""",
    )
    (tmp_path / "books.yaml").write_text(
        "- {id: 1, title: Atlas, credits: {people: [{code: 1}]}}"
    )
    (tmp_path / "authors.yaml").write_text("- {code: 1, name: Ada}")
    assert network(tmp_path) == {("Atlas", "By", "Ada")}


def test_shared_landing_page_preserves_dataset_identity(tmp_path):
    (tmp_path / "metadata.yaml").write_text("""catalogue:
  project: {pid: 'urn:root'}
  publications:
    - {pid: 'urn:p', title: Manual, dataset_links: [{dataset: 'urn:b', role: reuses}]}
  datasets:
    - {pid: 'urn:a', title: Raw, source_url: 'https://example.org/shared'}
    - {pid: 'urn:b', title: Derived, source_url: 'https://example.org/shared', source_datasets: ['urn:a']}
""")
    assert network(tmp_path) == {
        ("Manual", "Reuses", "Derived"),
        ("Derived", "Derived from", "Raw"),
    }


def test_typed_about_excludes_spurious_dataset(tmp_path):
    configure(
        tmp_path,
        """template: research
collections:
  stations: {data: stations.yaml, schema: list.json}
graph_types: {stations: Station}
relationships:
  - {from: research.publications, field: about, to: stations, label: Observes}
""",
    )
    (tmp_path / "stations.yaml").write_text("- {id: 'urn:1', name: Station1}")
    (tmp_path / "metadata.yaml").write_text("""catalogue:
  project: {pid: 'urn:root'}
  publications: [{pid: 'urn:p', title: Paper, about: ['urn:1']}]
  datasets: [{pid: 'urn:1', title: Unrelated}]
""")
    assert network(tmp_path) == {("Paper", "Observes", "Station1")}


@pytest.mark.parametrize("source", ["metadata.yaml", "paper.json"])
def test_visible_publication_is_linkable(tmp_path, source):
    configure(
        tmp_path,
        """template: research
collections:
  tools: {data: tools.yaml, schema: list.json}
graph_types: {tools: Tool}
relationships:
  - {from: tools, field: citations, to: research.publications, label: Cites}
""",
    )
    (tmp_path / "tools.yaml").write_text(
        "- {id: 1, name: Caliper, citations: ['urn:p']}"
    )
    (tmp_path / source).write_text(
        '{"@type":"Article","@id":"urn:p","name":"Manual"}'
        if source == "paper.json"
        else "catalogue: {project: {pid: 'urn:root'}, publications: [{pid: 'urn:p', title: Manual}]}"
    )
    assert network(tmp_path) == {("Caliper", "Cites", "Manual")}


def test_inherited_config_stays_valid_after_setup(tmp_path):
    configure(tmp_path, "template: base.yaml\n")
    (tmp_path / "base.yaml").write_text("""extends: generic
collections:
  compartments: {data: original.yaml, schema: list.json}
""")
    (tmp_path / "original.yaml").write_text("- {id: 1, name: Drawer}")
    before = (tmp_path / CONFIG).read_bytes()
    validate = ["validate", str(tmp_path)]
    assert main(validate) == 0
    code = main(["setup", str(tmp_path), "--template", "compartments"])
    if code:
        assert (tmp_path / CONFIG).read_bytes() == before
    assert main(validate) == 0


@pytest.mark.parametrize(
    "field,bad", [("url", "invalid url"), ("modified_at", "yesterday")]
)
def test_bundled_schema_formats(tmp_path, field, bad):
    assert main(["setup", str(tmp_path), "--template", "compartments"]) == 0
    data = tmp_path / "collections/compartments.yaml"
    doc = yaml.safe_load(data.read_text())
    doc["source"][field] = bad
    data.write_text(yaml.safe_dump(doc))
    assert main(["validate", str(tmp_path)]) == 1


def test_reference_fragment_omits_unrelated_metadata(tmp_path, monkeypatch):
    (tmp_path / "metadata.yaml").write_text(
        "catalogue: {project: {pid: 'urn:project'}, includes: [refs.yaml]}"
    )
    (tmp_path / "refs.yaml").write_text("""reference_list: true
publications:
  - {pid: 'pmid:1234', title: First}
  - {pid: 'urn:another', title: OtherTitle}
""")
    read(tmp_path)
    monkeypatch.setenv("SHACL_PY_ROOT", str(tmp_path))
    monkeypatch.setattr(
        "shacl_py.navigation.router", lambda **kwargs: {"route": "section=references"}
    )
    page = AppTest.from_file(str(files("shacl_py") / "app.py")).run(timeout=15)
    assert not page.exception and not page.error
    body = "".join(node.proto.body for node in page.get("html"))
    link = re.search(r'<a href="([^"]+)"[^>]*>First</a>', body)
    assert link
    fragment = unquote_plus(link[1])
    assert "OtherTitle" not in fragment and str(tmp_path) not in fragment


def test_group_search_opens_matching_member(tmp_path):
    configure(
        tmp_path,
        """template: generic
collections:
  stations:
    data: records.yaml
    schema: list.json
    presentation:
      terms: {field: tags, label: Tag}
      overview: [depth]
""",
    )
    (
        tmp_path / "records.yaml"
    ).write_text("""- {id: a, name: Station1, tags: [Atlantic], depth: 100}
- {id: b, name: Station2, tags: [Atlantic], depth: 200}
""")
    _, [collection] = read(tmp_path)
    detail = detail_view(collection, {"q": "Station2"})
    assert detail["row"]["depth"] == 200


def test_everything_keeps_declared_relationship(tmp_path):
    assert main(["setup", str(tmp_path), "--template", "compartments"]) == 0
    with (tmp_path / CONFIG).open("a") as out:
        out.write(
            "\nrelationships:\n  - {from: research.publications, field: dataset_links, value: dataset, to: research.datasets, label: Trained on}\n"
        )
    (tmp_path / "metadata.yaml").write_text("""catalogue:
  project: {pid: 'urn:root'}
  publications:
    - {pid: 'urn:p', title: Manual, dataset_links: [{dataset: 'urn:b', role: reuses}]}
  datasets: [{pid: 'urn:b', title: Readings}]
""")
    edge = ("Manual", "Trained on", "Readings")
    assert edge in network(tmp_path)
    assert edge in network(tmp_path, everything=True)


def test_json_escaped_identifier_round_trip(tmp_path):
    configure(
        tmp_path,
        """template: generic
collections:
  tools: {data: records.json, schema: list.json}
""",
    )
    (tmp_path / "records.json").write_text(
        json.dumps([{"id": "🧭", "name": "Compass"}])
    )
    _, [collection] = read(tmp_path)
    identifier = next(iter(collection.entries))
    assert unquote_plus(url({}, entry=identifier)) == "#entry=🧭"


def test_publication_without_data_and_rejected_flat_file(tmp_path):
    path = tmp_path / "metadata.yaml"
    path.write_text("""catalogue:
  project: {pid: 'urn:root'}
  publications: [{pid: 'urn:article', title: Review}]
""")
    project, _ = read(tmp_path)
    [article] = [i for i in project.index.items if i.is_publication]
    assert not article.has_folder and not project.index.neighbours(article)
    assert project.index.locations[article] == "metadata.yaml"
    path.write_text("pid: urn:article\nlocal_folder: .\nreview_status: useful\n")
    before = path.read_bytes()
    assert main(["validate", str(tmp_path)]) == 1
    assert main(["setup", str(tmp_path), "--no-input"]) == 1
    assert path.read_bytes() == before
    for command in ["init", "generate", "import-zotero"]:
        with pytest.raises(SystemExit):
            main([command])


def test_native_dataset_link_is_resolved_across_sources(tmp_path):
    (tmp_path / "metadata.yaml").write_text("""catalogue:
  project: {pid: 'urn:root'}
  includes: [more.yaml]
""")
    (tmp_path / "more.yaml").write_text("""publications:
  - {pid: 'urn:p', title: Review, dataset_links: [{dataset: 'urn:d', role: reuses}]}
""")
    (tmp_path / "project.json").write_text(
        '{"@type":"Dataset","@id":"urn:d","name":"Rows"}'
    )
    project, _ = read(tmp_path)
    [paper] = [i for i in project.index.items if i.is_publication]
    [dataset] = [i for i in project.index.items if i.is_dataset]
    assert project.index.locations[paper] == "more.yaml"
    assert project.index.neighbours(paper)[dataset] == "Reuses"
    assert dataset.route == {"record": "project.json", "entry": "0"}
    assert network(tmp_path) == {("Review", "Reuses", "Rows")}


@pytest.mark.parametrize("reverse", [False, True])
def test_url_alias_is_used_only_for_one_identity(tmp_path, reverse):
    page = "https://example.org/shared"
    source = tmp_path / "project.json"
    first = {"@type": "Dataset", "@id": "urn:a", "source_url": page, "name": "First"}
    second = first | {"@id": "urn:b", "name": "Second"}
    anonymous = {"@type": "Dataset", "location": page, "name": "Copy"}
    for rows, count in [([first, anonymous], 1), ([first, second, anonymous], 3)]:
        source.write_text(json.dumps(rows[::-1] if reverse else rows))
        project, _ = read(tmp_path)
        assert len(set(project.index.keys.values())) == count


def test_shared_collection_documents_parsed_and_checked_once_per_load(
    tmp_path, monkeypatch
):
    from shacl_py import collection

    configure(
        tmp_path,
        """template: generic
collections:
  lots: {data: catalog.json, schema: list.json}
  inventory: {data: catalog.json, schema: list.json}
""",
    )
    path = tmp_path / "catalog.json"
    rows = [{"id": i, "name": f"Entry {i}"} for i in range(5000)]
    path.write_text(json.dumps(rows))
    checked = []
    validate = collection.validate_document

    def track(schema, document, content):
        checked.append(schema)
        return validate(schema, document, content)

    monkeypatch.setattr(collection, "validate_document", track)
    _, [a, b] = read(tmp_path)
    assert len(checked) == 1 and len(a.entries) == 5000
    assert a.entries["123"] is b.entries["123"]
    path.write_text('[{"id":1,"name":"New"}]')
    assert len(read(tmp_path)[1][0].entries) == 1 and len(checked) == 2
    for bad in [
        '[{"id":"a","id":"b","name":"Duplicate"}]',
        '[{"id":NaN,"name":"Bad"}]',
        " " * 1_000_001,
    ]:
        path.write_text(bad)
        assert main(["validate", str(tmp_path)]) == 1


@pytest.mark.parametrize(
    ("name", "role", "enabled"),
    [("compartments", "", False), ("areas", "research_role: compartments", True)],
)
def test_roles_and_custom_term_categories(tmp_path, name, role, enabled):
    configure(
        tmp_path,
        f"""template: research
collections:
  {name}:
    data: records.yaml
    schema: list.json
    {role}
    presentation:
      terms: {{field: tags, label: Tag}}
      overview: [depth]
""",
    )
    (tmp_path / "records.yaml").write_text("- {id: 1, name: Station, tags: [Atlantic]}")
    (tmp_path / "metadata.yaml").write_text("""catalogue:
  project:
    pid: urn:root
    term_vocabulary: [{id: 'urn:topic', label: Coast, category: Sampling site, role: subject}]
  publications: [{pid: 'urn:p', title: Survey, index_terms: [{subject: 'urn:topic'}]}]
""")
    project, records = read(tmp_path)
    idx = project.index
    items = [i for i in idx.items if i.is_publication]
    browser = BrowserIndex(
        items,
        idx.key_for,
        TermIndex(items, idx.key_for),
        [r for r in records if isinstance(r, Collection)],
        {},
        idx,
    )
    kinds = browser.page({})["kinds"]
    assert "Sampling site" in kinds
    assert ("Compartment" in kinds) == enabled


def test_figures_do_not_reorder_the_default_dataset(tmp_path):
    (tmp_path / "metadata.yaml").write_text("""catalogue:
  project: {pid: 'urn:root'}
  publications:
    - pid: urn:paper
      title: Report
      figures: [{label: Chart, related_datasets: ['urn:second']}]
      dataset_links:
        - {dataset: 'urn:first', role: describes}
        - {dataset: 'urn:second', role: reuses}
  datasets:
    - {pid: 'urn:first', title: Observations}
    - {pid: 'urn:second', title: Summary}
""")
    project, _ = read(tmp_path)
    [paper] = [i for i in project.index.items if i.is_publication]
    assert [
        (item.label, role) for item, role in project.index.neighbours(paper).items()
    ] == [("Observations", "Describes"), ("Summary", "Reuses")]
