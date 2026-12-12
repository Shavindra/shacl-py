"""Linked Concepts records within a project, validated offline."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from functools import cache, cached_property
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from jsonschema.validators import validator_for

from shacl_py.attachments import attachment_path
from shacl_py.catalogue_files import catalogue_parts, merged_catalogue
from shacl_py.files import local_path
from shacl_py.project import RESEARCH_TYPES, research_rules

SCHEMAS = Path(__file__).parent / "schemas"


@cache
def record_validator(name):
    schema = json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))
    return validator_for(schema)(schema)


def title(entity):
    return (
        entity.get("title")
        or entity.get("display_label")
        or entity.get("source_url")
        or entity["pid"]
    )


@dataclass
class Catalogue:
    metadata: Path
    graph: dict
    document: dict
    relationships: tuple = dataclass_field(default_factory=research_rules)
    reference_ids: frozenset[str] = frozenset()
    origins: dict[str, Path] = dataclass_field(default_factory=dict)

    @property
    def folder(self):
        return self.metadata.parent

    @property
    def data(self):
        return self.graph["project"]

    @cached_property
    def links(self):
        outgoing = defaultdict(list)
        for pid, rule, identifier, label in native_links(
            self.graph, self.relationships
        ):
            outgoing[pid].append((rule, identifier, label))
        return outgoing


def relationship_fields(graph, type_key, row):
    """Expose the review table's outputs on the publication they describe."""
    if type_key == "research.publications":
        return row | {
            "@review_outputs": [
                output
                for review in graph.get("reviews", [])
                if review["publication"] == row["pid"]
                for output in review.get("outputs", [])
            ]
        }
    return row


def native_links(graph, rules):
    for rule in rules:
        if rule.source not in RESEARCH_TYPES or rule.target not in RESEARCH_TYPES:
            continue
        for row in graph.get(rule.source.split(".")[1], []):
            for identifier, label in rule.references(
                relationship_fields(graph, rule.source, row)
            ):
                yield row["pid"], rule, identifier, label


def validate_structure(graph):
    problems = [
        f"{error.json_path}: {error.message}"
        for error in record_validator("catalogue").iter_errors(graph)
    ]
    if problems:
        raise ValueError("\n".join(problems))


def validate_catalogue(graph, root, *, relationships=None, defer_links=False):
    """Check standalone references locally or let ProjectLinks resolve a full load."""
    if isinstance(graph, dict) and "includes" in graph:
        graph = merged_catalogue(graph, catalogue_parts(graph, root / "metadata.yaml"))
    validate_structure(graph)
    publications = graph.get("publications", [])
    datasets = graph.get("datasets", [])
    validate_index_terms(
        graph["project"].get("term_vocabulary", []), [*publications, *datasets]
    )
    paper_ids = {paper["pid"] for paper in publications}
    dataset_ids = {dataset["pid"] for dataset in datasets}
    seen = set()
    for entity in [graph["project"], *publications, *datasets]:
        pid = entity["pid"]
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*:\S+", pid):
            raise ValueError(f"pid: expected an identifier with a scheme, got {pid!r}")
        if pid in seen:
            raise ValueError(f"duplicate pid {pid}")
        seen.add(pid)
        for field in ("title", "display_label"):
            if field in entity and not entity[field].strip():
                raise ValueError(f"{pid}: {field} must contain text")
        try:
            for name in entity.get("attachments", []):
                attachment_path(root, name)
            base = local_path(root, entity.get("local_folder", "."), directory=True)
            for group in entity.get("file_groups", []):
                for selection in group["paths"]:
                    local_path(base, selection)
            if "notebook_path" in entity:
                path = local_path(root, entity["notebook_path"])
                if path.is_dir():
                    raise ValueError("notebook_path must identify a file")
        except ValueError as error:
            raise ValueError(f"{pid}: {error}") from error
    rules = research_rules() if relationships is None else relationships
    ids = {"research.publications": paper_ids, "research.datasets": dataset_ids}
    for owner, rule, identifier, _ in native_links(graph, rules):
        if not defer_links and identifier not in ids[rule.target]:
            raise ValueError(
                f"{owner}: {rule.field} references unknown {RESEARCH_TYPES[rule.target]} {identifier}"
            )
    parents = {
        dataset["pid"]: dataset.get("source_datasets", []) for dataset in datasets
    }
    try:
        TopologicalSorter(parents).prepare()
    except CycleError as error:
        raise ValueError(f"cyclic source_datasets: {error.args[1]}") from error
    reviewed = set()
    for review in graph.get("reviews", []):
        paper = review["publication"]
        if paper not in paper_ids or paper in reviewed:
            raise ValueError(f"unknown or duplicate review publication {paper}")
        reviewed.add(paper)
        for output in review.get("outputs", []):
            if output not in dataset_ids:
                raise ValueError(f"review {paper}: unknown output dataset {output}")


def validate_index_terms(definitions, records):
    vocabulary = {}
    roles = {}
    for term in definitions:
        key = term["id"]
        if key in vocabulary:
            raise ValueError(f"term_vocabulary: duplicate term {key}")
        vocabulary[key] = [term["broader"]] if "broader" in term else []
        roles[key] = term.get("role")
    for key, parents in vocabulary.items():
        if parents and parents[0] not in vocabulary:
            raise ValueError(
                f"term_vocabulary: {key} has unknown broader term {parents[0]}"
            )
    try:
        for key in TopologicalSorter(vocabulary).static_order():
            if parents := vocabulary[key]:
                inherited = roles[parents[0]]
                if inherited and roles[key] and roles[key] != inherited:
                    raise ValueError(
                        f"term_vocabulary: {key} and its broader term have different roles"
                    )
                roles[key] = roles[key] or inherited
    except CycleError as error:
        raise ValueError(f"cyclic broader terms: {error.args[1]}") from error
    for record in records:
        for assignment in record.get("index_terms", []):
            fields = assignment.keys() & {"subject", "property", "term"}
            for field in fields:
                key = assignment[field]
                if key not in vocabulary:
                    raise ValueError(
                        f"{record['pid']}: unknown index_terms {field} {key}"
                    )
                role = "property" if field == "term" and "subject" in fields else field
                if role != "term" and roles[key] and roles[key] != role:
                    raise ValueError(
                        f"{record['pid']}: {key} is a {roles[key]}, used as {role}"
                    )
