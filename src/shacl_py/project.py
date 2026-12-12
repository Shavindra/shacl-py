"""Project-wide catalogue templates. Paths in a project template use the project root."""

import json
import re
from dataclasses import dataclass, field
from functools import cache
from importlib.metadata import entry_points
from pathlib import Path
from typing import TYPE_CHECKING

from ruamel.yaml import YAML
from ruamel.yaml.constructor import SafeConstructor
from ruamel.yaml.error import YAMLError

from shacl_py.files import read_metadata, scoped_path

if TYPE_CHECKING:
    from shacl_py.project_links import ProjectLinks

CONFIG = ".shacl-py/config.yaml"
TEMPLATES = Path(__file__).with_name("project_templates")
RESEARCH_TYPES = {
    "research.publications": "publication",
    "research.datasets": "dataset",
}
RESEARCH_VIEWS = {"references", "papers", "datasets", "records", "terms"}


class CatalogueConstructor(SafeConstructor):
    """Keep ISO dates as written for JSON Schema format validation."""


CatalogueConstructor.add_constructor(
    "tag:yaml.org,2002:timestamp", SafeConstructor.construct_scalar
)


def read_json(content):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    value = json.loads(content, object_pairs_hook=unique)
    json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return value


def read_document(content):
    reader = YAML(typ="safe", pure=True)
    reader.Constructor = CatalogueConstructor
    try:
        value = reader.load(content)
        # Reject YAML-only values and cyclic aliases before validation or display.
        json.dumps(value, allow_nan=False)
        return value
    except (TypeError, ValueError, YAMLError) as error:
        raise ValueError(str(error)) from error


def mapping(value, name):
    if not isinstance(value, dict):
        raise TypeError(f"{name}: expected a mapping")
    return value


def text_field(settings, name, default=None):
    value = settings.get(name, default)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name}: expected a non-empty string")
    return value


def collection_key(key):
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", key):
        raise ValueError(f"invalid collection ID {key!r} (use letters, digits, - or _)")
    return key


def project_root(path):
    if path.is_dir():
        return path.resolve()
    return next(
        (p for p in path.absolute().parents if (p / CONFIG).is_file()),
        path.parent.resolve(),
    )


def document(path):
    value = (read_json if path.suffix == ".json" else read_document)(
        read_metadata(path)
    )
    return mapping({} if value is None else value, str(path))


@cache
def bundled(name):
    if name not in ("generic", "research"):
        raise ValueError(f"unknown bundled project template {name!r}")
    return document(TEMPLATES / f"{name}.yaml")


def field_values(value, path):
    """Walk a dotted field path, expanding lists at any level."""
    if isinstance(value, list):
        for entry in value:
            yield from field_values(entry, path)
    elif not path:
        if value is not None:
            yield value
    elif isinstance(value, dict):
        yield from field_values(value.get(path[0]), path[1:])


@dataclass(frozen=True)
class Relationship:
    source: str
    field: str
    target: str
    label: str
    value: str = ""
    label_from: str = ""
    inverse: str = ""

    def references(self, row):
        for entry in field_values(row, self.field.split(".")):
            label = self.label
            target = entry
            if self.value:
                if not isinstance(entry, dict) or self.value not in entry:
                    raise ValueError(
                        f"{self.field}: expected a reference in {self.value!r}"
                    )
                target = entry[self.value]
            if (
                self.label_from
                and isinstance(entry, dict)
                and (name := entry.get(self.label_from))
            ):
                if not isinstance(name, str):
                    raise ValueError(
                        f"{self.label_from}: expected a relationship label"
                    )
                label = name[:1].upper() + name[1:]
            if (
                isinstance(target, bool)
                or not isinstance(target, (str, int))
                or not str(target).strip()
            ):
                raise ValueError(f"{self.field}: expected a record ID")
            yield str(target), label


def relationships(definitions, types):
    if not isinstance(definitions, list):
        raise TypeError("relationships: expected a list")
    rules = []
    for definition in definitions:
        mapping(definition, "relationship")
        source, path, target, label = (
            text_field(definition, key) for key in ("from", "field", "to", "label")
        )
        if source not in types or target not in types:
            raise ValueError(
                f"relationship {source}.{path}: unknown record type {source if source not in types else target!r}"
            )
        if any(not part for part in path.split(".")):
            raise ValueError(f"relationship {source}: invalid field path {path!r}")
        options = {
            k: text_field(definition, k)
            for k in ("value", "label_from", "inverse")
            if k in definition
        }
        rules.append(Relationship(source, path, target, label, **options))
    # A child template can redefine the display or extraction of an inherited link.
    return tuple({(r.source, r.field, r.target): r for r in rules}.values())


@cache
def research_rules():
    return relationships(bundled("research")["relationships"], RESEARCH_TYPES)


@cache
def catalogue_sync_provider(name):
    matches = entry_points(group="shacl_py.catalogue_sync", name=name)
    if len(matches) != 1:
        raise ValueError(
            f"Expected one installed catalogue sync provider named {name!r}. "
            "Install or update this project's Python environment."
        )
    return next(iter(matches)).load()


@dataclass
class Project:
    adapter: str
    navigation: dict
    home: str | list | None
    graph_types: dict
    collections: dict
    relationships: tuple
    integrations: list
    catalogue_sync: dict = field(default_factory=dict)
    index: ProjectLinks | None = field(default=None, init=False, repr=False)

    def sync_local_files(self, root, state):
        """Only run a provider explicitly configured and installed in this environment."""
        if not self.catalogue_sync:
            return False, []
        provider = self.catalogue_sync["provider"]
        return catalogue_sync_provider(provider)(root, self.catalogue_sync, state)

    def default_view(self, views, counts):
        if isinstance(self.home, str) and self.home in views:
            return self.home
        for key in self.home if isinstance(self.home, list) else ():
            if key == "collections":
                key = next(
                    (name for name in views if name.startswith("collection/")), None
                )
            if key in views and counts[key] != 0:
                return key
        return next(iter(views), None)

    def graph_kind(self, type_key, title):
        if type_key in self.graph_types:
            return self.graph_types[type_key] or None
        return (
            title
            if type_key in self.collections and self.graph_types.get("*")
            else None
        )


def merge_settings(base, override):
    """Override collections by ID and append relationship declarations."""
    settings = base | override
    if "graph_types" in override:
        settings["graph_types"] = base.get("graph_types", {}) | mapping(
            override["graph_types"], "graph_types"
        )
    if "collections" in override:
        merged = dict(base.get("collections", {}))
        for key, fields in mapping(override["collections"], "collections").items():
            merged[key] = (
                (merged[key] | mapping(fields, key)) if key in merged else fields
            )
        settings["collections"] = merged
    if "relationships" in base and "relationships" in override:
        if not isinstance(override["relationships"], list):
            raise TypeError("relationships: expected a list")
        settings["relationships"] = base["relationships"] + override["relationships"]
    return settings


def template_settings(root, name, parents=()):
    if name in ("research", "generic"):
        return bundled(name)
    manifest = scoped_path(root, name)
    if manifest in parents:
        raise ValueError(f"cyclic project templates at {name!r}")
    if not manifest.is_file():
        raise ValueError(f"unknown project template {name!r}")
    local = document(manifest)
    parent = template_settings(
        root, text_field(local, "extends", "generic"), (*parents, manifest)
    )
    return merge_settings(parent, local)


def load_project(root, *, config=None):
    path = scoped_path(root, CONFIG)
    try:
        if config is None:
            config = document(path) if path.exists() or path.is_symlink() else {}
        defaults = template_settings(root, text_field(config, "template", "research"))
        settings = merge_settings(defaults, config)
        adapter = settings.get("adapter")
        if adapter not in ("collections", "research"):
            raise ValueError(f"unknown project adapter {adapter!r}")
        collections = mapping(settings.get("collections", {}), "collections")
        for key in collections:
            collection_key(key)
        types = set(collections) | (
            RESEARCH_TYPES.keys() if adapter == "research" else set()
        )
        nav = mapping(settings.get("navigation"), "navigation")
        views = {"collections", "graph"} | (
            RESEARCH_VIEWS if adapter == "research" else set()
        )
        if not nav or nav.keys() - views:
            raise ValueError(
                f"navigation: expected one or more views from {sorted(views)}"
            )
        for view in nav:
            text_field(nav, view)
        home = settings.get("home")
        if (
            home is not None
            and not isinstance(home, str)
            and not (
                isinstance(home, list) and all(isinstance(key, str) for key in home)
            )
        ):
            raise TypeError("home: expected a view ID or an ordered list of view IDs")
        graph_types = mapping(settings.get("graph_types", {}), "graph_types")
        for key in graph_types:
            if key == "*":
                if type(graph_types[key]) is not bool:
                    raise ValueError("graph_types.*: expected true or false")
            elif key in types:
                if graph_types[key] is not False:
                    text_field(graph_types, key)
            else:
                raise ValueError(f"graph_types: unknown record type {key!r}")
        integrations = settings.get("integrations", [])
        if not isinstance(integrations, list) or any(
            provider != "zotero" or adapter != "research" for provider in integrations
        ):
            raise ValueError("integrations: Zotero requires the research adapter")
        sync = mapping(settings.get("catalogue_sync", {}), "catalogue_sync")
        if sync:
            text_field(sync, "provider")
        return Project(
            adapter,
            nav,
            home,
            graph_types,
            collections,
            relationships(settings.get("relationships", []), types),
            integrations,
            sync,
        )
    except (OSError, ValueError, TypeError) as error:
        raise ValueError(f"{path}: {error}") from error
