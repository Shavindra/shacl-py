"""Resolve declared references once for record pages, validation and the network."""

from collections import defaultdict
from dataclasses import dataclass

from shacl_py.catalogue import Catalogue, relationship_fields, title
from shacl_py.collection import Collection
from shacl_py.project import RESEARCH_TYPES, research_rules


@dataclass(frozen=True)
class Record:
    type_key: str
    identifier: str
    label: str
    group: str
    source: str = ""

    @property
    def route(self):
        if self.source:
            return {"record": self.source, "entry": self.identifier}
        return {"section": f"collection/{self.type_key}", "entry": self.identifier}


class ProjectLinks:
    def __init__(self, project, sources, root):
        self.records = []
        self.edges = {}
        self.pages = defaultdict(dict)
        self.errors = []
        by_id = defaultdict(list)
        by_type = defaultdict(list)

        def register(ref, row):
            self.records.append(ref)
            by_id[ref.type_key, ref.identifier].append(ref)
            by_type[ref.type_key].append((ref, row))

        for source in sources:
            if isinstance(source, Collection):
                for identifier, row in source.entries.items():
                    register(
                        Record(
                            source.key,
                            identifier,
                            row[source.label_field],
                            source.title,
                        ),
                        row,
                    )
            elif isinstance(source, Catalogue):
                name = source.metadata.relative_to(root).as_posix()
                for key in RESEARCH_TYPES:
                    for row in source.graph.get(key.split(".")[1], []):
                        register(
                            Record(
                                key,
                                row["pid"],
                                title(row),
                                RESEARCH_TYPES[key].title(),
                                name,
                            ),
                            relationship_fields(source.graph, key, row),
                        )
        for rule in project.relationships:
            for origin, row in by_type[rule.source]:
                try:
                    for identifier, label in rule.references(row):
                        targets = by_id[rule.target, identifier]
                        local = [r for r in targets if r.source == origin.source]
                        candidates = local or targets
                        if len(candidates) != 1:
                            problem = "unknown" if not candidates else "ambiguous"
                            self.errors.append(
                                f"{rule.source}[{origin.identifier}].{rule.field}: {problem} {rule.target} {identifier!r}"
                            )
                            continue
                        target = candidates[0]
                        self.edges[origin, label, target] = None
                        if origin.source and target.source and rule in research_rules():
                            # The research views already display these links in their dataset and paper tabs.
                            continue
                        self.pages[self.page_key(origin.route)][label, target] = None
                        self.pages[self.page_key(target.route)][
                            rule.inverse or f"{label} (incoming)", origin
                        ] = None
                except ValueError as error:
                    self.errors.append(
                        f"{rule.source}[{origin.identifier}].{rule.field}: {error}"
                    )

    @staticmethod
    def page_key(route):
        return route.get("section"), route.get("record"), route.get("entry")

    def links_for(self, route):
        return self.pages.get(self.page_key(route), ())
