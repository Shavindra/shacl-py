"""Offline schema validation and filesystem-only discovery."""

import glob
import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import yaml

from shacl_py.catalogue import SCHEMAS, Catalogue, record_validator, validate_catalogue
from shacl_py.catalogue_files import catalogue_parts, merged_catalogue
from shacl_py.collection import Collection, load_collections
from shacl_py.files import (
    FILE_PATTERN_SLOTS,
    IGNORED,
    _file_row,
    _paths_below,
    in_git_tree,
    read_metadata,
)
from shacl_py.native import MetadataSource, entities, read_sources, read_store
from shacl_py.project import RESEARCH_TYPES, load_project, project_root
from shacl_py.project_links import ProjectLinks
from shacl_py.sources import METADATA_FILES

__all__ = [
    "FILE_PATTERN_SLOTS",
    "SCHEMAS",
    "Paper",
    "discover",
    "list_files",
    "load_records",
    "project_files",
    "read_metadata",
    "record_validator",
    "validate_file_patterns",
]

DATA_PATTERNS = tuple(
    f"**/*.{suffix}"
    for suffix in (
        "csv",
        "csv.gz",
        "tsv",
        "tsv.gz",
        "xls",
        "xlsx",
        "xlsm",
        "ods",
        "parquet",
        "feather",
        "arrow",
        "h5",
        "hdf5",
        "npy",
        "npz",
        "tif",
        "tiff",
    )
)
DATASET_PATTERNS = (
    "**/README",
    "**/README.*",
    "**/LICENSE",
    "**/LICENSE.*",
    "**/CITATION.cff",
    "**/.studyminimeta.yaml",
    "**/dataset_description.json",
    "**/datapackage.json",
    "metadata.yaml",
    "project.json",
    "paper.json",
    "metalad.json",
)


@dataclass
class Paper:
    metadata: Path
    folder: Path
    data: dict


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


def validate_file_patterns(rules: dict):
    validator = record_validator()
    for slot, value in rules.items():
        for error in validator.descend(value, validator.schema["properties"][slot]):
            raise ValueError(f"{slot}: {error.message}")


def load_records(
    root: Path, *, metalad=False, project=None, include_linked=False
) -> tuple[list[Paper | Catalogue | MetadataSource | Collection], list[str]]:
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
            collections, errors, claimed = load_collections(root, project=project)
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
                    graph, path.parent, relationships=project.relationships
                )
                legacy = {
                    key: value for key, value in data.items() if key != "catalogue"
                }
                if legacy:
                    problem = next(record_validator().iter_errors(legacy), None)
                    if problem:
                        raise ValueError(f"legacy record: {problem.message}")
                reference_ids = frozenset(
                    paper["pid"]
                    for part in parts.values()
                    if part.get("reference_list")
                    for paper in part.get("publications", [])
                )
                records.append(
                    Catalogue(path, graph, data, project.relationships, reference_ids)
                )
                continue
            if (
                isinstance(data, dict)
                and "pid" in data
                and not any(
                    slot in data
                    for slot in ("local_folder", "review_status", *FILE_PATTERN_SLOTS)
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
            problems = list(record_validator().iter_errors(data))
            if problems:
                for error in problems:
                    field = ".".join(map(str, error.absolute_path)) or "record"
                    errors.append(f"{path}: {field}: {error.message}")
                continue
            folder_value = Path(data["local_folder"])
            if folder_value.is_absolute():
                raise ValueError("local_folder must be relative to metadata.yaml")
            folder = (path.parent / folder_value).resolve()
            if not folder.is_relative_to(root):
                raise ValueError("local_folder escapes the supplied root")
            if not folder.is_dir():
                raise ValueError("local_folder does not exist or is not a directory")
            records.append(Paper(path, folder, data))
        except (OSError, TypeError, ValueError, yaml.YAMLError) as error:
            errors.append(f"{path}: {error}")
    for path in paths:
        if path.name != "metadata.yaml":
            try:
                records.extend(read_sources(path, root))
            except (OSError, ValueError, TypeError, yaml.YAMLError) as error:
                errors.append(f"{path}: {error}")
    if (
        single_file
        and linked_collections
        and any(isinstance(r, Catalogue) for r in records)
    ):
        all_records, project_errors = load_records(base, project=project)
        return (all_records if include_linked else records), list(
            dict.fromkeys([*errors, *project_errors])
        )
    project.index = ProjectLinks(project, records, base)
    errors.extend(project.index.errors)
    return records, errors


def _compile_patterns(patterns):
    return [
        re.compile(
            glob.translate(str(PurePosixPath(p)), recursive=True, seps="/"),
            re.IGNORECASE,
        )
        for p in patterns
    ]


def list_files(folder: Path, section: str) -> list[dict]:
    """List a directory without applying the viewer's display rules."""
    return [
        _file_row(path, str(path.relative_to(folder)))
        for path in _paths_below(folder / section, skip_hidden_dirs=False)
    ]


def project_files(record: Paper) -> tuple[list[dict], list[dict]]:
    """Classify paths relative to local_folder, without opening file contents."""
    data = record.data.get("data_file_patterns")
    dataset = record.data.get("dataset_file_patterns")
    data_rules = _compile_patterns(DATA_PATTERNS if data is None else data)
    dataset_rules = _compile_patterns(DATASET_PATTERNS if dataset is None else dataset)
    check_pointers = in_git_tree(record.folder)
    data_rows, dataset_rows = [], []
    for path in _paths_below(record.folder, skip_hidden_dirs=True):
        if path.name.casefold() in {".git", ".gitkeep", ".keep", ".ds_store"}:
            continue
        relative = path.relative_to(record.folder).as_posix()
        if any(rule.fullmatch(relative) for rule in dataset_rules):
            dataset_rows.append(_file_row(path, relative, check_pointers))
        elif any(rule.fullmatch(relative) for rule in data_rules):
            data_rows.append(_file_row(path, relative, check_pointers))
    return data_rows, dataset_rows
