"""Project-selected record collections backed by local JSON Schemas."""

from dataclasses import dataclass, field
from pathlib import Path

from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for
from referencing import Registry
from referencing.exceptions import Unresolvable

from shacl_py.catalogue import record_validator
from shacl_py.files import read_metadata, scoped_path
from shacl_py.project import (
    CONFIG,
    collection_key,
    load_project,
    mapping,
    read_document,
    read_json,
    text_field,
)

BUNDLED_TEMPLATES = Path(__file__).with_name("collection_templates")


def bundled_templates():
    return sorted(p.parent.name for p in BUNDLED_TEMPLATES.glob("*/template.yaml"))


def resolve_template(name_or_path):
    """Return a bundled template's directory for its name, otherwise the given path."""
    path = Path(name_or_path).expanduser()
    if not path.exists() and name_or_path in bundled_templates():
        return BUNDLED_TEMPLATES / name_or_path
    return path


@dataclass
class Collection:
    key: str
    title: str
    label_field: str
    field_labels: dict[str, str]
    entries: dict[str, dict]
    context: dict
    presentation: dict
    project_root: Path | None
    research_role: str | None = None
    groups: list = field(default_factory=list)

    @property
    def section(self):
        return f"collection/{self.key}"


def read_template(path):
    if path.is_dir() and not path.is_symlink():
        path = path / "template.yaml"
    try:
        settings = mapping(read_document(read_metadata(path)), "template")
        collection_key(settings.get("id"))
        for asset in ("example", "schema"):
            scoped_path(path.parent, text_field(settings, asset))
        if "linkml" in settings:
            scoped_path(path.parent, text_field(settings, "linkml"))
    except (OSError, TypeError, ValueError) as error:
        raise ValueError(f"{path}: {error}") from error
    return path, settings


def template_assets(manifest, settings):
    names = [manifest.name, settings["schema"], settings["example"]]
    if "linkml" in settings:
        names.append(settings["linkml"])
    return names


def validate_document(schema_path, document, schema_text):
    try:
        schema = read_json(
            schema_text if schema_text is not None else read_metadata(schema_path)
        )
        if not isinstance(schema, (dict, bool)):
            raise TypeError("expected a JSON Schema object or boolean")
        if isinstance(schema, dict) and "$schema" in schema:
            text_field(schema, "$schema")
            cls = validator_for(schema, default=None)
            if cls is None:
                raise ValueError(
                    f"unsupported JSON Schema dialect {schema['$schema']!r}"
                )
        else:
            cls = validator_for(schema)
        cls.check_schema(schema)
        # An empty registry resolves bundled references without network access.
        validator = cls(schema, registry=Registry(), format_checker=cls.FORMAT_CHECKER)
        issue = next(validator.iter_errors(document), None)
    except (OSError, ValueError, TypeError, SchemaError, Unresolvable) as error:
        raise ValueError(f"{schema_path}: {error}") from error
    if issue:
        raise ValueError(f"{issue.json_path}: {issue.message}")


def parse_collection(
    key, settings, schema_path, content, *, schema_text=None, project_root=None
):
    document = (
        read_json if str(settings.get("data", "")).endswith(".json") else read_document
    )(content)
    validate_document(schema_path, document, schema_text)
    return collection_from_document(key, settings, document, project_root)


def collection_from_document(key, settings, document, project_root):
    role = settings.get("research_role")
    if role is not None and role != "compartments":
        raise ValueError(f"unknown research_role {role!r}")
    title = text_field(settings, "title", key)
    id_field = text_field(settings, "id_field", "id")
    label_field = text_field(settings, "label_field", "name")
    labels = mapping(settings.get("field_labels", {}), "field_labels")
    for label_key in labels:
        text_field(labels, label_key)
    presentation = settings.get("presentation", {})
    if "presentation" in settings:
        issue = next(
            record_validator("collection-view").iter_errors(presentation), None
        )
        if issue:
            raise ValueError(f"presentation {issue.json_path}: {issue.message}")
    context = {}
    rows = document
    if "records" in settings:
        slot = text_field(settings, "records")
        mapping(document, "catalogue")
        rows = document.get(slot)
        context = {k: v for k, v in document.items() if k != slot}
    if not isinstance(rows, list):
        raise TypeError(
            f"{settings.get('records', 'catalogue')}: expected a list of records"
        )
    entries = {}
    for i, row in enumerate(rows):
        mapping(row, f"record [{i}]")
        identifier = row.get(id_field)
        if type(identifier) not in (str, int) or not str(identifier).strip():
            raise ValueError(f"record [{i}].{id_field}: expected a non-empty ID")
        identifier = str(identifier)
        if identifier in entries:
            raise ValueError(f"record [{i}].{id_field}: duplicate ID {identifier!r}")
        try:
            text_field(row, label_field)
        except ValueError as error:
            raise ValueError(f"record [{i}].{error}") from error
        entries[identifier] = row
    collection = Collection(
        key,
        title,
        label_field,
        labels,
        entries,
        context,
        presentation,
        project_root,
        research_role=role,
    )
    if presentation:
        from shacl_py.collection_view import collection_groups

        if (
            presentation.get("source")
            and context.get(presentation["source"]) is not None
        ):
            mapping(context[presentation["source"]], presentation["source"])
        collection.groups = collection_groups(collection)
    return collection


def load_collections(root, *, only=None, project=None, pending=None):
    """Load each configured collection independently and claim its data file."""
    collections, errors, paths = [], [], set()
    try:
        config = scoped_path(root, CONFIG)
        definitions = (project or load_project(root)).collections
    except (OSError, TypeError, ValueError) as error:
        return [], [f"{root / CONFIG}: {error}"], paths
    documents = {}
    checked = set()
    for key, definition in definitions.items():
        if only is not None and (
            not isinstance(definition, dict)
            or not isinstance(definition.get("data"), str)
            or root / definition["data"] != only
        ):
            continue
        location = f"{config}: collections.{key}"
        try:
            collection_key(key)
            mapping(definition, "collection")
            data = scoped_path(root, text_field(definition, "data"))
            paths.add(data)
            if pending and pending[0].key == key:
                collections.append(pending[0])
                paths.update(pending[1])
                continue
            location = f"{data} (collection {key})"
            base = root
            if "template" in definition:
                path, defaults = read_template(
                    scoped_path(root, text_field(definition, "template"))
                )
                if only is None:
                    paths.update(
                        path.parent / name for name in template_assets(path, defaults)
                    )
                if "schema" not in definition:
                    base = path.parent
                definition = defaults | definition
            schema = scoped_path(base, text_field(definition, "schema"))
            if only is None:
                paths.add(schema)
            if data not in documents:
                parser = read_json if data.suffix == ".json" else read_document
                documents[data] = parser(read_metadata(data))
            document = documents[data]
            if (data, schema) not in checked:
                validate_document(schema, document, None)
                checked.add((data, schema))
            collections.append(
                collection_from_document(key, definition, document, root)
            )
        except (OSError, TypeError, ValueError) as error:
            errors.append(f"{location}: {error}")
    return collections, errors, paths
