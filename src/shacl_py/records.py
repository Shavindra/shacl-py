"""Offline schema validation and filesystem-only discovery."""

import os
from pathlib import Path

import yaml

from shacl_py.catalogue import Catalogue, record_validator, validate_catalogue
from shacl_py.catalogue_files import catalogue_parts, merged_catalogue
from shacl_py.collection import Collection, load_collections
from shacl_py.files import (
    IGNORED,
    read_metadata,
)
from shacl_py.native import MetadataSource, entities, read_sources, read_store
from shacl_py.project import RESEARCH_TYPES, load_project, project_root
from shacl_py.project_links import ProjectLinks
from shacl_py.sources import METADATA_FILES


def discover(root: Path, names=("metadata.yaml",)) -> list[Path]:
    if not root.is_dir():
        raise ValueError(f"{root}: not a directory")
    found = []
    for directory, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in IGNORED
            and d != ".shacl-py"
            and not Path(directory, d).is_symlink()
        )
        found.extend(Path(directory, name) for name in set(names).intersection(files))
    return sorted(found)


def load_records(
    root: Path, *, metalad=False, project=None, include_linked=False, pending=None
) -> tuple[list[Catalogue | MetadataSource | Collection], list[str]]:
    base = project_root(root)
    try:
        project = project or load_project(base)
    except (OSError, ValueError, TypeError) as error:
        return [], [str(error)]
    single_file = root.is_file() or (root.is_symlink() and not root.is_dir())
    research = project.adapter == "research"
    records, errors = [], []
    if single_file:
        if metalad:
            raise ValueError("--metalad requires a dataset directory")
        path = root.parent.resolve() / root.name
        collections, errors, claimed = load_collections(
            base, only=path, project=project
        )
        linked_collections = any(
            r.source not in RESEARCH_TYPES or r.target not in RESEARCH_TYPES
            for r in project.relationships
        )
        if path in claimed:
            if linked_collections:
                # A single file can refer to records in the rest of the project.
                all_records, errors = load_records(base, project=project)
                if include_linked:
                    if collections:
                        project.home = collections[0].section
                    return all_records, errors
            else:
                project.index = ProjectLinks(project, collections, base)
            return collections, errors
        if not research or (
            path.name not in METADATA_FILES and path.suffix not in (".json", ".jsonl")
        ):
            raise ValueError(f"{path}: expected a metadata file")
        paths, root = [path], path.parent
    else:
        root = root.resolve()
        if not root.is_dir():
            raise ValueError(f"{root}: not a directory")
        if metalad and not research:
            raise ValueError("--metalad requires the research adapter")
        paths = []
        if not metalad:
            collections, errors, claimed = load_collections(
                root, project=project, pending=pending
            )
            records.extend(collections)
            if research:
                paths = [
                    path
                    for path in discover(root, METADATA_FILES)
                    if path not in claimed
                ]
        if research:
            try:
                records.extend(read_store(root))
            except (OSError, TypeError, ValueError, RuntimeError) as error:
                errors.append(f"{root}: could not read MetaLad metadata: {error}")
        if metalad and not records and not errors:
            errors.append(f"{root}: no stored MetaLad metadata found")
    included = set()
    for path in sorted(
        (p for p in paths if p.name == "metadata.yaml"), key=lambda p: len(p.parts)
    ):
        if path in included:
            continue
        try:
            data = yaml.safe_load(read_metadata(path))
            if isinstance(data, dict) and "catalogue" in data:
                graph = data["catalogue"]
                parts = {}
                if isinstance(graph, dict):
                    parts = catalogue_parts(graph, path)
                    included.update(parts)
                    graph = merged_catalogue(graph, parts)
                validate_catalogue(
                    graph,
                    path.parent,
                    relationships=project.relationships,
                    defer_links=True,
                )
                if data.keys() - {"catalogue"}:
                    raise ValueError("use catalogue.publications for paper metadata")
                reference_ids = frozenset(
                    paper["pid"]
                    for part in parts.values()
                    if part.get("reference_list")
                    for paper in part.get("publications", [])
                )
                records.append(
                    Catalogue(
                        path,
                        graph,
                        data,
                        project.relationships,
                        reference_ids,
                        {
                            row["pid"]: source
                            for source, part in parts.items()
                            for slot in ("datasets", "publications")
                            for row in part.get(slot, [])
                        },
                    )
                )
                continue
            if (
                isinstance(data, dict)
                and "pid" in data
                and not any(
                    slot in data
                    for slot in (
                        "local_folder",
                        "review_status",
                        "data_file_patterns",
                        "dataset_file_patterns",
                    )
                )
            ):
                concepts = record_validator("catalogue")
                for kind in (
                    "Thing",
                    "Project",
                    "Publication",
                    "Dataset",
                    "LocalPublication",
                    "LocalDataset",
                ):
                    if not list(concepts.descend(data, concepts.schema["$defs"][kind])):
                        break
                else:
                    raise ValueError("record does not match a bundled Concepts type")
                records.append(
                    MetadataSource(
                        path.relative_to(root).as_posix(),
                        path.parent,
                        data,
                        list(entities(data, "Concepts record")),
                    )
                )
                continue
            raise ValueError(
                "unsupported metadata format. Put papers under catalogue.publications (datasets are optional)"
            )
        except (OSError, TypeError, ValueError, yaml.YAMLError) as error:
            errors.append(f"{path}: {error}")
    for path in paths:
        if path.name != "metadata.yaml":
            try:
                records.extend(read_sources(path, base))
            except (OSError, ValueError, TypeError, yaml.YAMLError) as error:
                errors.append(f"{path}: {error}")
    if single_file and linked_collections and records:
        all_records, project_errors = load_records(base, project=project)
        return (all_records if include_linked else records), list(
            dict.fromkeys([*errors, *project_errors])
        )
    project.index = ProjectLinks(project, records, base)
    errors.extend(project.index.errors)
    return records, errors
