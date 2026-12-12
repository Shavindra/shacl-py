"""Terms and their direct uses, shared by the term browser and research graph."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from shacl_py.attributes import is_method_group, label_of, predicate_of, short_iri
from shacl_py.browser import dataset_links
from shacl_py.catalogue import Catalogue
from shacl_py.methods import (
    MethodIndex,
    declared_file_records,
    file_attributes,
    nodes,
    techniques,
)
from shacl_py.terms import resolve


@dataclass(eq=False)
class Entry:
    id: str
    label: str
    kind: str
    names: set = field(default_factory=set)
    uses: set = field(default_factory=set)
    parent: Entry | None = None
    relation: str = "Broader term"
    collection: dict | None = None

    @property
    def route(self):
        return {"section": "terms", "kind": self.kind, "selected": self.id}


def properties(attributes):
    for node in nodes(attributes):
        if is_method_group(node):
            continue
        if node.get("unit") and predicate_of(node):
            yield predicate_of(node), label_of(node)
        yield from properties(node.get("attributes"))


class BrowserIndex:
    def __init__(self, items, key_for, terms, collections, namespaces, index=None):
        self.entries = {}
        self.records = {}
        self.descriptions = defaultdict(list)
        self.owners = defaultdict(set)
        self.children = defaultdict(list)
        self.methods = MethodIndex(collections, namespaces.values())
        self.aliases = {key: value[0] for key, value in self.methods.aliases.items()}
        for collection in collections:
            if collection.research_role == "compartments":
                for group in collection.groups:
                    entry = self.add(
                        "Compartment",
                        group.terms[0] if group.terms else group.entry,
                        group.name,
                    )
                    entry.collection = {
                        "section": collection.section,
                        "entry": group.entry,
                    }
                    for row in group.members.values():
                        aliases = row.get(collection.presentation.get("aliases"), [])
                        if isinstance(aliases, str):
                            aliases = [aliases]
                        entry.names.update(
                            a for a in aliases or [] if isinstance(a, str)
                        )

        by_source = {(i.ref, i.key): key_for(i) for i in items if i.is_dataset}
        self.roles = {}
        vocabularies = {}
        for item in items:
            key = key_for(item)
            self.records.setdefault(key, terms.records.get(key, item))
            self.descriptions[key].append(item)
            if isinstance(item.source, Catalogue) and item.ref not in vocabularies:
                vocabulary = {
                    v["id"]: v for v in item.source.data.get("term_vocabulary", [])
                }
                vocabularies[item.ref] = vocabulary
                for identifier in vocabulary:
                    if term := resolve(vocabulary, identifier):
                        self.add_term(term, vocabulary)
            for topic in terms.topics(key):
                for term in topic.terms:
                    self.add_term(term, vocabularies.get(item.ref, {})).uses.add(key)
            for record in [
                item.fields,
                *declared_file_records(item).values(),
                *item.linked_files,
                *(
                    {"attributes": list(file_attributes(rows))}
                    for rows in getattr(item.source, "file_records", {}).values()
                    if item.is_dataset
                ),
            ]:
                attrs = record.get("attributes", [])
                facets = self.methods.facets(record)
                for subject in facets.subjects:
                    self.add(
                        "Compartment", subject, self.methods.compartments[subject]
                    ).uses.add(key)
                for _, _, technique in techniques(attrs):
                    identifier = technique["defined_by"]
                    self.add(
                        "Technique", identifier, self.methods.labels[identifier]
                    ).uses.add(key)
                for predicate, label in properties(attrs):
                    self.add("Property", predicate, label).uses.add(key)
            if item.is_publication and index is not None:
                for _, target, role in index.outgoing[item]:
                    if target.is_dataset:
                        dataset = key_for(target)
                        self.owners[dataset].add(key)
                        self.roles[key, dataset] = role
            elif item.is_publication and isinstance(item.source, Catalogue):
                for identifier, role in dataset_links(item).items():
                    if (item.ref, identifier) in by_source:
                        dataset = by_source[item.ref, identifier]
                        self.owners[dataset].add(key)
                        self.roles[key, dataset] = role
        for entry in self.entries.values():
            if entry.parent:
                self.children[entry.parent].append(entry)

    def add(self, kind, identifier, label):
        if kind == "Compartment":
            identifier = short_iri(identifier)
            identifier = self.aliases.get(identifier, identifier)
        key = (kind, identifier)
        if key not in self.entries:
            self.entries[key] = Entry(identifier, label, kind)
        entry = self.entries[key]
        entry.names.add(label)
        return entry

    def add_term(self, term, vocabulary):
        kind = "Property" if term.role == "property" else term.category
        entry = self.add(kind, term.id, term.label)
        entry.names.update(term.aliases)
        if term.broader:
            parent = self.add_term(term.broader, vocabulary)
            if parent is not entry:
                entry.parent = parent
                entry.relation = vocabulary.get(term.id, {}).get(
                    "broader_relation", entry.relation
                )
        return entry

    def usage(self, entry):
        uses = {key: "" for key in entry.uses}
        pending = list(self.children[entry])
        seen = {entry}
        while pending:
            child = pending.pop()
            if child not in seen:
                seen.add(child)
                for key in child.uses:
                    uses.setdefault(key, child.label)
                pending.extend(self.children[child])
        papers = {k for k in uses if self.records[k].is_publication}
        datasets = set(uses) - papers
        groups = defaultdict(list)
        for key in sorted(datasets, key=lambda k: self.records[k].label.casefold()):
            for owner in self.owners[key] or {None}:
                groups[owner].append(
                    (self.records[key], uses[key], self.roles.get((owner, key), ""))
                )
        papers.update(groups.keys() - {None})
        return {
            "papers": [
                (self.records[key], uses.get(key), groups[key])
                for key in sorted(
                    papers, key=lambda k: self.records[k].label.casefold()
                )
            ],
            "standalone": groups[None],
            "datasets": len(datasets),
            "inherited": any(uses.values()),
        }

    def page(self, params):
        entries = sorted(
            self.entries.values(), key=lambda e: (e.label.casefold(), e.id)
        )
        counts = Counter(e.kind for e in entries)
        kinds = ["All", *sorted(counts, key=str.casefold)]

        kind = params.get("kind", "All")
        search = params.get("filter", "").strip().casefold()
        visible = [
            e
            for e in entries
            if kind in ("All", e.kind)
            and any(search in name.casefold() for name in [e.id, *e.names])
        ]
        rows = []
        if kind == "Compartment":
            visible_set = set(visible)

            def visit(e, depth):
                rows.append((e, depth))
                for child in sorted(self.children[e], key=lambda c: c.label.casefold()):
                    if child in visible_set:
                        visit(child, depth + 1)

            for e in visible:
                if e.parent not in visible_set:
                    visit(e, 0)
        else:
            rows = [(e, 0) for e in visible]
        selected = next(
            (
                e
                for e in visible
                if e.id == params.get("selected")
                and e.kind == params.get("selected_kind", kind)
            ),
            None,
        )
        selected = selected or (rows[0][0] if rows else None)
        usage = {e: self.usage(e) for e in visible}
        return {
            "rows": rows,
            "selected": selected,
            "usage": usage,
            "kinds": kinds,
            "kind": kind,
            "counts": counts,
            "total": len(entries),
            "children": self.children,
        }
