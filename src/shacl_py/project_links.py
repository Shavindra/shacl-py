"""Resolve declared references once for record pages, validation and the network."""

from collections import defaultdict
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter

from shacl_py.browser import (
    dataset_keys,
    identifiers,
    items_from,
    neighbours,
    publication_key,
)
from shacl_py.catalogue import Catalogue, relationship_fields
from shacl_py.collection import Collection
from shacl_py.project import RESEARCH_TYPES, research_rules


@dataclass(frozen=True)
class Record:
    type_key: str
    identifier: str
    label: str
    group: str
    source: str = ""
    entry: str | None = None

    @property
    def route(self):
        if self.source:
            return {
                "record": self.source,
                "entry": self.entry if self.entry is not None else self.identifier,
            }
        return {"section": f"collection/{self.type_key}", "entry": self.identifier}


class ProjectLinks:
    def __init__(self, project, sources, root):
        self.items = list(items_from(sources, root))
        papers = [i for i in self.items if i.is_publication]
        datasets = [i for i in self.items if i.is_dataset]
        self.keys = dataset_keys(papers, datasets)
        self.keys.update(
            (i, publication_key(i)) for i in self.items if i not in self.keys
        )
        self.aliases = defaultdict(list)
        self.locations = {}
        for item, identity in self.keys.items():
            self.aliases[identity].append(item)
            self.locations[item] = (
                item.source.origins.get(item.key, item.source.metadata)
                .relative_to(root)
                .as_posix()
                if isinstance(item.source, Catalogue)
                else item.ref
            )
        self.declared = defaultdict(set)
        self.related = defaultdict(dict)
        self.outgoing = defaultdict(list)
        self.incoming = defaultdict(list)
        self.records = []
        self.edges = {}
        self.pages = defaultdict(dict)
        self.errors = []
        by_id = defaultdict(list)
        by_type = defaultdict(list)

        item_for = {}
        parents = TopologicalSorter()

        def register(ref, row, aliases=None):
            self.records.append(ref)
            for alias in aliases if aliases is not None else {ref.identifier}:
                by_id[ref.type_key, alias].append(ref)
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
        for item in self.items:
            if not (key := item.research_type):
                continue
            row = item.fields
            aliases = identifiers(row)
            identifier = next(
                (
                    row[k]
                    for k in ("pid", "@id", "identifier")
                    if isinstance(row.get(k), str)
                ),
                item.key,
            )
            ref = Record(
                key,
                identifier,
                str(item.label),
                RESEARCH_TYPES[key].title(),
                item.ref,
                item.key,
            )
            item_for[ref] = item
            if item.is_dataset:
                location = row.get("source_url") or row.get("location")
                if isinstance(location, str) and location.startswith(
                    ("https://", "http://")
                ):
                    aliases.add(location)
            if self.keys[item][0] == "doi":
                doi = self.keys[item][1]
                aliases.update((doi, "doi:" + doi, "https://doi.org/" + doi))
            if isinstance(item.source, Catalogue):
                row = relationship_fields(item.source.graph, key, row)
            register(ref, row, aliases)
        for rule in project.relationships:
            self.declared[rule.source].add(rule.field.split(".")[0])
            for origin, row in by_type[rule.source]:
                try:
                    for identifier, label in rule.references(row):
                        targets = by_id[rule.target, identifier]
                        # A declared ID outranks a secondary alias such as a landing page.
                        exact = [r for r in targets if r.identifier == identifier]
                        targets = exact or targets
                        local = [r for r in targets if r.source == origin.source]
                        candidates = {}
                        for candidate in local or targets:
                            identity = (
                                self.keys[item_for[candidate]]
                                if candidate in item_for
                                else candidate
                            )
                            candidates.setdefault(identity, candidate)
                        if len(candidates) != 1:
                            problem = "unknown" if not candidates else "ambiguous"
                            self.errors.append(
                                f"{rule.source}[{origin.identifier}].{rule.field}: {problem} {rule.target} {identifier!r}"
                            )
                            continue
                        target = next(iter(candidates.values()))
                        if origin in item_for and target in item_for:
                            a, b = item_for[origin], item_for[target]
                            if (
                                rule.field == "source_datasets"
                                and a.is_dataset
                                and b.is_dataset
                            ):
                                parents.add(self.keys[a], self.keys[b])
                            self.related[a][b] = label
                            self.related[b][a] = rule.inverse or label
                            self.outgoing[a].append((rule, b, label))
                            self.incoming[b].append((rule, a, label))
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

        try:
            parents.prepare()
        except CycleError as exc:
            self.errors.append(f"cyclic source_datasets: {exc.args[1]}")
        for siblings in self.aliases.values():
            if len(siblings) < 2:
                continue
            links = {
                edge: None
                for sibling in siblings
                for edge in self.links_for(sibling.route)
            }
            related = {
                target: role
                for i in siblings
                for target, role in self.related[i].items()
            }
            for sibling in siblings:
                self.pages[self.page_key(sibling.route)].update(links)
                self.related[sibling] = related | self.related[sibling]

    def key_for(self, item):
        return self.keys[item]

    def neighbours(self, item):
        # Prefer an explicitly typed relationship to any inferred association.
        links = neighbours(item, self.items, self.declared) | self.related[item]
        # The first linked record is the initial selection. Keep the authored
        # order even when a figure or a review also mentions a later dataset.
        return {other: links[other] for other in self.items if other in links}

    @staticmethod
    def page_key(route):
        return route.get("section"), route.get("record"), route.get("entry")

    def links_for(self, route):
        return self.pages.get(self.page_key(route), ())
