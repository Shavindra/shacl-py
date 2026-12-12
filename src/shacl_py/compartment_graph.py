"""Research graph projections using the same identities as the Terms browser."""

import re
from collections import Counter

from shacl_py.graph import KEYWORD_FIELDS, GraphNode, RecordGraph, metadata_labels

STYLES = {
    "Has dataset": "has-dataset",
    "From metadata": "metadata",
    "Keyword match": "keyword-match",
    "Text match": "text-match",
    "Part of": "hierarchy",
    "Is a": "hierarchy",
    "Broader term": "hierarchy",
    "Technique": "metadata",
    "Keyword": "metadata",
    "Property": "metadata",
}
STRENGTH = {"From metadata": 3, "Keyword match": 2, "Text match": 1}


def research_graph(index, base, mode, roll, query):
    compartments = [e for e in index.entries.values() if e.kind == "Compartment"]
    focused = mode == "compartments"
    base_nodes = {tuple(sorted(n.route.items())): n for n in base.nodes}
    records = {}
    corpus = {}
    for key, descriptions in index.descriptions.items():
        keywords, prose = [], []
        for item in descriptions:
            node = base_nodes.get(tuple(sorted(item.route.items())))
            if node is not None:
                records.setdefault(key, node)
            keywords.extend(metadata_labels(item.fields, KEYWORD_FIELDS))
            prose.extend(
                v
                for v in (
                    item.label,
                    item.fields.get("abstract"),
                    item.fields.get("description"),
                )
                if isinstance(v, str)
            )
        if key in records:
            corpus[key] = " ".join(keywords), " ".join(prose)

    def displayed(entry):
        seen = set()
        while (
            roll
            and entry.parent
            and entry.parent.kind == "Compartment"
            and entry.parent not in seen
        ):
            seen.add(entry)
            entry = entry.parent
        return entry

    comp_nodes = {}
    matches = {}
    for entry in compartments:
        target = displayed(entry)
        if target not in comp_nodes:
            comp_nodes[target] = GraphNode(
                "Compartment",
                target.label,
                target.collection or target.route,
                "compartment",
            )
        patterns = [re.escape(name.strip()) for name in entry.names if name.strip()]
        pattern = re.compile(
            r"(?<!\w)(?:" + "|".join(patterns) + r")(?!\w)", re.IGNORECASE
        )
        for key, (keywords, prose) in corpus.items():
            if key in entry.uses:
                how = "From metadata"
            elif pattern.search(keywords):
                how = "Keyword match"
            elif pattern.search(prose):
                how = "Text match"
            else:
                continue
            if STRENGTH[how] > STRENGTH.get(matches.get((key, target)), 0):
                matches[key, target] = how
    edges = {
        (records[key], how, comp_nodes[target])
        for (key, target), how in matches.items()
    }
    active = {key for key, _ in matches}
    linked = {target for _, target in matches}
    for entry, node in comp_nodes.items():
        if entry not in linked:
            node.marker = "empty-compartment"
        if entry.parent in comp_nodes:
            edges.add((node, entry.relation, comp_nodes[entry.parent]))
    explicit = {}
    for a, p, b in base.edges:
        explicit.setdefault((a, b), set()).add(p)
    for dataset, owners in index.owners.items():
        if dataset not in records or (focused and dataset not in active):
            continue
        for owner in owners & records.keys():
            a, b = records[owner], records[dataset]
            for label in explicit.get((a, b), {"Has dataset"}):
                edges.add((a, label, b))
            active.add(owner)

    nodes = set(comp_nodes.values())
    if focused:
        nodes.update(records[key] for key in active)
    else:
        nodes.update(records.values())
        for entry in index.entries.values():
            uses = entry.uses & records.keys()
            if entry.kind == "Compartment" or not uses:
                continue
            node = GraphNode("Term", entry.label, entry.route, "term")
            nodes.add(node)
            edges.update((records[key], entry.kind, node) for key in uses)
        # Keep template-defined relationships alongside the research projection.
        by_route = {tuple(sorted(n.route.items())): n for n in nodes}
        for a, p, b in base.edges:
            if "label" in (a.marker, b.marker):
                continue
            a = by_route.get(tuple(sorted(a.route.items())), a)
            b = by_route.get(tuple(sorted(b.route.items())), b)
            edges.add((a, p, b))
            nodes.update((a, b))
        nodes.update(
            n
            for n in base.nodes
            if n.marker.startswith("record")
            and tuple(sorted(n.route.items())) not in by_route
        )
    if query:
        hits = {
            n
            for n in nodes
            if query in (n.label + " " + " ".join(n.route.values())).casefold()
        }
        edges = {e for e in edges if e[0] in hits or e[2] in hits}
        nodes = hits | {node for a, _, b in edges for node in (a, b)}

    def order(n):
        return n.label.casefold(), tuple(sorted(n.route.items()))

    return RecordGraph(
        sorted(nodes, key=order),
        sorted(edges, key=lambda e: (order(e[0]), e[1], order(e[2]))),
        None,
    )


def graph_stats(graph):
    evidence = Counter(label for _, label, _ in graph.edges)
    compartments = [n for n in graph.nodes if n.kind == "Compartment"]
    return (
        f"{len(compartments)} compartments · "
        f"{sum(n.marker == 'empty-compartment' for n in compartments)} with no linked papers or datasets · "
        f"{evidence['From metadata']} from metadata · {evidence['Keyword match']} from keywords · "
        f"{evidence['Text match']} text matches"
    )


def relationship_filter(graph, selected):
    """Use V4's evidence categories for filtering, retaining provenance on edges."""

    def category(edge):
        return "Compartment" if edge[2].kind == "Compartment" else edge[1]

    counts = Counter(category(edge) for edge in graph.edges)
    options = {
        k: counts.pop(k, 0)
        for k in ("Has dataset", "Compartment", "Technique", "Property", "Keyword")
    }
    options.update(sorted(counts.items()))
    if not selected:
        return graph, options
    edges = [edge for edge in graph.edges if category(edge) == selected]
    visible = {node for a, _, b in edges for node in (a, b)}
    nodes = [
        n
        for n in graph.nodes
        if n in visible or (selected == "Compartment" and n.kind == selected)
    ]
    return RecordGraph(nodes, edges, None), options
