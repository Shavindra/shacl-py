"""Navigation over authored Concepts records and native metadata sources."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import PureWindowsPath

from shacl_py.catalogue import Catalogue
from shacl_py.collection import Collection
from shacl_py.files import (
    _file_row,
    folder_listing,
    grouped_files,
    in_git_tree,
    scoped_path,
)
from shacl_py.native import MetadataSource, declared_title
from shacl_py.sources import doi_identifier


def searchable(value):
    return json.dumps(value, ensure_ascii=False, default=str).casefold()


def identifiers(fields):
    return {
        value
        for key in ("pid", "@id", "identifier")
        if isinstance(value := fields.get(key), str)
    }


REFERENCE_FIELDS = {
    "about",
    "at_location",
    "author",
    "citation",
    "conforms_to",
    "contributor",
    "dataset",
    "depends_on",
    "depiction",
    "hasPart",
    "isBasedOn",
    "isPartOf",
    "object",
    "part_of",
    "parts",
    "roles",
    "same_as",
    "sameAs",
    "source_datasets",
    "subjectOf",
    "version_of",
}


def direct_references(fields):
    """Yield the predicate and identifier or inline node for each direct link."""
    for name, value in fields.items():
        if not isinstance(name, str) or name.startswith("@"):
            continue
        if name == "relations" and isinstance(value, dict):
            for identifier in value:
                yield name, identifier
            continue
        if name == "characterized_by":
            for statement in value if isinstance(value, list) else [value]:
                if isinstance(statement, dict) and isinstance(
                    predicate := statement.get("predicate"), str
                ):
                    yield predicate, statement.get("object")
            continue
        if isinstance(value, dict):
            value = value.get("@list", value.get("@set", value))
        for target in value if isinstance(value, list) else [value]:
            if (
                isinstance(target, str)
                and name in REFERENCE_FIELDS
                or (
                    isinstance(target, dict)
                    and "@value" not in target
                    and (identifiers(target) or "@type" in target)
                )
            ):
                yield name, target


def references(fields):
    """Collect identifiers, including links inside nested descriptions."""
    found = set()

    def visit(node):
        if isinstance(node, dict):
            for _, target in direct_references(node):
                if isinstance(target, str):
                    found.add(target)
                elif isinstance(target, dict):
                    found.update(identifiers(target))
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for child in node:
                if isinstance(child, dict):
                    found.update(identifiers(child))
                visit(child)

    visit(fields)
    return found


@dataclass(eq=False)
class Item:
    source: Catalogue | MetadataSource
    ref: str
    key: str
    kind: str
    fields: dict

    @property
    def label(self):
        return (
            declared_title(self.fields)
            or self.fields.get("pid")
            or self.fields.get("@id")
            or self.fields.get("source_url")
            or self.ref
        )

    @property
    def route(self):
        return {"record": self.ref, "entry": self.key}

    @property
    def folder(self):
        if isinstance(self.source, MetadataSource):
            return self.source.folder
        return scoped_path(self.source.folder, self.fields.get("local_folder", "."))

    @property
    def has_folder(self):
        return (
            not isinstance(self.source, Catalogue)
            or self.is_project
            or "local_folder" in self.fields
        )

    @property
    def linked_files(self):
        if self.is_dataset and isinstance(self.source, Catalogue):
            return self.fields.get("linked_files", [])
        return []

    def has_type(self, *names):
        return any(
            kind.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1].casefold()
            in names
            for kind in self.kind.split(", ")
        )

    @property
    def is_dataset(self):
        return self.has_type("dataset", "localdataset")

    @property
    def is_publication(self):
        return self.has_type(
            "publication", "localpublication", "scholarlyarticle", "article"
        )

    @property
    def research_type(self):
        if self.is_publication:
            return "research.publications"
        if self.is_dataset:
            return "research.datasets"
        return None

    @property
    def is_project(self):
        return isinstance(self.source, Catalogue) and self.fields is self.source.data


def source_content(source):
    if isinstance(source, Catalogue):
        return source.document
    return source.content


def items_from(records, root):
    for source in records:
        if isinstance(source, Collection):
            continue
        if isinstance(source, MetadataSource):
            for i, (kind, fields) in enumerate(source.entries):
                yield Item(source, source.reference, str(i), kind, fields)
            if not source.entries:
                yield Item(source, source.reference, "", "Metadata source", {})
            continue
        ref = source.metadata.relative_to(root).as_posix()
        if isinstance(source, Catalogue):
            yield Item(source, ref, source.data["pid"], "Project", source.data)
            for slot, kind in (
                ("publications", "Publication"),
                ("datasets", "Dataset"),
            ):
                for fields in source.graph.get(slot, []):
                    yield Item(source, ref, fields["pid"], kind, fields)


def publication_key(item):
    """Use a declared DOI or global PID. Unidentified entries stay source-specific."""
    if item.is_publication:
        for field in ("doi", "source_url", "sameAs", "pid", "@id", "identifier"):
            if doi := doi_identifier(item.fields.get(field)):
                return ("doi", doi)
        for field in ("pid", "@id", "identifier"):
            value = item.fields.get(field)
            if isinstance(value, str) and value:
                return (
                    ("pid", value) if global_id(value) else ("source", item.ref, value)
                )
    return ("source", item.ref, item.key)


def global_id(value):
    """JSON-LD relative and blank-node IDs are local to the source document."""
    return isinstance(value, str) and bool(
        re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", value)
    )


def dataset_keys(papers, datasets):
    """Use explicit identities first. A shared landing page is never an ID."""
    keys = {}
    locations = defaultdict(list)
    imported = defaultdict(set)
    by_source = {(d.ref, d.key): d for d in datasets}
    for paper in papers:
        if isinstance(paper.source, Catalogue) and paper.has_folder:
            for identifier in dataset_links(paper):
                if dataset := by_source.get((paper.ref, identifier)):
                    imported[paper.folder, dataset.label].add(dataset)
    for dataset in datasets:
        for field in ("pid", "@id", "identifier"):
            value = dataset.fields.get(field)
            if isinstance(value, str) and value:
                keys[dataset] = (
                    ("dataset-id", value)
                    if global_id(value)
                    else ("dataset-source", dataset.ref, value)
                )
                break
        location = dataset.fields.get("source_url") or dataset.fields.get("location")
        if isinstance(location, str) and location.startswith(("https://", "http://")):
            locations[location].append(dataset)
    for group in locations.values():
        candidates = {keys[d] for d in group if d in keys}
        if len(candidates) == 1:
            for d in group:
                keys.setdefault(d, next(iter(candidates)))
    for dataset in datasets:
        if dataset.ref.rsplit("/", 1)[-1] == ".studyminimeta.yaml":
            matches = imported[dataset.folder, dataset.label]
            if len(matches) == 1:
                keys.setdefault(dataset, keys[next(iter(matches))])
        keys.setdefault(dataset, ("dataset-source", dataset.ref, dataset.key))
    return keys


def dataset_roles(item):
    if item.is_publication and isinstance(item.source, Catalogue):
        for rule, identifier, label in item.source.links.get(item.key, ()):
            if rule.target == "research.datasets":
                yield identifier, label


def dataset_links(item):
    # An explicit role takes precedence over a review output in the detail view.
    return dict(dataset_roles(item))


def neighbours(item, items, declared=None):
    """Keep declared relationships distinct from records sharing a metadata location."""
    result = {}
    if isinstance(item.source, Catalogue):
        siblings = [
            other
            for other in items
            if other.source is item.source and other is not item
        ]
        if item.is_project:
            result.update((other, "") for other in siblings)
    own_ids = identifiers(item.fields)

    def inferred(record):
        excluded = (declared or {}).get(record.research_type, ())
        return references({k: v for k, v in record.fields.items() if k not in excluded})

    own_values = inferred(item)
    for other in items:
        if (
            other is item
            or other in result
            or (other.source is item.source and isinstance(item.source, Catalogue))
        ):
            continue
        ids = identifiers(other.fields)
        if ids & own_ids:
            result[other] = "Same identifier"
        elif ids & own_values or (own_ids and own_ids.intersection(inferred(other))):
            result[other] = "Linked in metadata"
        elif other.source is item.source:
            result[other] = "In this metadata source"
        elif item.has_folder and other.has_folder and other.folder == item.folder:
            result[other] = "In this folder"
    return result


def file_metadata(records):
    result = defaultdict(list)
    for record in records:
        if isinstance(record, MetadataSource):
            for path, rows in record.file_records.items():
                result[record.folder / path].extend(rows)
    return result


def linked_file_parts(name):
    """Split a relative virtual path; retain unusual legacy names as root labels."""
    parts = tuple(name.split("/"))
    if (
        "\\" in name
        or "\x00" in name
        or PureWindowsPath(name).drive
        or any(part in ("", ".", "..") for part in parts)
    ):
        return (name,)
    return parts


def linked_file_selection(files, directory="."):
    """List direct children of a virtual folder without accessing the filesystem."""
    parent = () if directory == "." else tuple(directory.split("/"))
    if parent and linked_file_parts(directory) != parent:
        return [], []
    folders, rows = set(), []
    for linked in files:
        parts = linked_file_parts(linked["name"])
        if parts[: len(parent)] != parent or len(parts) <= len(parent):
            continue
        if len(parts) > len(parent) + 1:
            folders.add("/".join(parts[: len(parent) + 1]))
        else:
            rows.append(
                {
                    "name": parts[-1],
                    "path": linked["name"],
                    "parent": "/".join(parts[:-1]),
                    "file": linked,
                }
            )
    return sorted(folders, key=str.casefold), rows


def file_selection(item, directory, *, folder_mode=False):
    """Return the selected groups or one level of a local folder."""
    source = item.source
    if isinstance(source, Catalogue) and item.fields.get("file_groups"):
        groups = grouped_files(source.folder, item.fields)
        if item.is_dataset:
            docs = {
                r["Relative path"]
                for g, rows in groups
                if g.get("section") == "documentation"
                for r in rows
            }
            groups = [
                (
                    g,
                    rows
                    if g.get("section") == "documentation"
                    else [r for r in rows if r["Relative path"] not in docs],
                )
                for g, rows in groups
            ]
        return [], [(g["label"], rows) for g, rows in groups]
    if not item.has_folder:
        return [], []
    base = item.folder
    if isinstance(source, MetadataSource) and source.file_records and not folder_mode:
        check_pointers = in_git_tree(base)
        rows = [
            _file_row(base / name, name, check_pointers)
            for name in sorted(source.file_records)
        ]
        return [], [("Recorded files", rows)]
    if not base.is_dir():
        return [], []
    folders, rows = folder_listing(base, directory)
    return folders, [
        ("Source folder" if isinstance(source, MetadataSource) else "Folder", rows)
    ]
