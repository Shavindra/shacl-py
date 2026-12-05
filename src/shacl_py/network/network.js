import "./vendor/d3-7.9.0.min.js";

const d3 = globalThis.d3;
const marks = {
    record: d3.symbol().type(d3.symbolCircle).size(240)(),
    "record-square": d3.symbol().type(d3.symbolSquare).size(235)(),
    "record-triangle": d3.symbol().type(d3.symbolTriangle).size(235)(),
    paper: d3.symbol().type(d3.symbolCircle).size(265)(),
    dataset: d3.symbol().type(d3.symbolSquare).size(245)(),
    label: d3.symbol().type(d3.symbolDiamond).size(125)(),
};

function caption(title) {
    const lines = [""];
    for (const word of title.split(/\s+/)) {
        const last = lines.length - 1;
        const line = [lines[last], word].filter(Boolean).join(" ");
        if (line.length <= 24) {
            lines[last] = line;
        } else if (lines[last] && last === 0) {
            lines.push(word);
        } else {
            lines[last] = line.slice(0, 23).trimEnd() + "…";
            break;
        }
    }
    return lines.map(line => line.length > 24 ? line.slice(0, 23).trimEnd() + "…" : line);
}

// Keep each visible child beside its parent, one level farther from the centre.
function compartmentRing(nodes, edges) {
    const compartments = nodes.filter(n => n.kind === "Compartment");
    const byId = new Map(compartments.map(n => [n.id, n]));
    const hierarchy = edges.filter(e => e.style === "hierarchy" && byId.has(e.source) && byId.has(e.target));
    const children = d3.group(hierarchy, e => e.target);
    const childIds = new Set(hierarchy.map(e => e.source));
    const ordered = [];
    const visited = new Set();
    function visit(node, depth) {
        if (visited.has(node)) return;
        visited.add(node);
        node.depth = depth;
        ordered.push(node);
        for (const edge of children.get(node.id) || []) visit(byId.get(edge.source), depth + 1);
    }
    for (const n of compartments) if (!childIds.has(n.id)) visit(n, 0);
    for (const n of compartments) visit(n, 0);
    return ordered;
}

function edgePath({source, target, bend}) {
    const {x, y} = source;
    if (source === target) {
        const r = 30 + Math.abs(bend);
        return `M${x-6},${y-8}c${-r},${-r*1.6} ${r+12},${-r*1.6} 12,0`;
    }
    const dx = target.x - x;
    const dy = target.y - y;
    const length = Math.hypot(dx, dy) || 1;
    const nx = dx / length, ny = dy / length;
    const cx = (x + target.x) / 2 - ny * bend;
    const cy = (y + target.y) / 2 + nx * bend;
    return `M${x+nx*11},${y+ny*11}Q${cx},${cy} ${target.x-nx*12},${target.y-ny*12}`;
}

export default function ({parentElement, data}) {
    const research = Boolean(data.mode);
    const container = parentElement.querySelector(".network");
    container.classList.toggle("research", research);
    const svg = d3.select(parentElement.querySelector(".canvas"));
    svg.selectAll("*").remove();
    const defs = svg.append("defs");
    defs.append("marker").attr("id", "network-arrow").attr("viewBox", "0 0 8 8")
        .attr("refX", 7).attr("refY", 4).attr("markerWidth", 6).attr("markerHeight", 6)
        .attr("orient", "auto").append("path").attr("d", "M0,0 L8,4 L0,8 Z").attr("fill", "#858b87");
    const layer = svg.append("g").attr("class", "viewport");

    // D3 mutates coordinates and link endpoints. Keep Streamlit's input intact.
    const nodes = data.nodes.map(node => ({...node, lines: caption(node.label)}));
    const edges = data.edges.map(edge => ({...edge}));
    const pairs = d3.group(edges, e => JSON.stringify([e.source, e.target].sort()));
    for (const group of pairs.values()) {
        group.forEach((edge, i) => {
            edge.bend = (i - (group.length - 1) / 2) * (edge.source <= edge.target ? 35 : -35);
        });
    }
    const ring = data.mode === "compartments" ? compartmentRing(nodes, edges) : [];
    const radius = Math.max(160, ring.length * 15);
    ring.forEach((n, i) => {
        n.angle = 2 * Math.PI * i / ring.length - Math.PI / 2;
        const distance = radius + n.depth * 28;
        n.fx = distance * Math.cos(n.angle);
        n.fy = distance * Math.sin(n.angle);
    });
    const simulation = d3.forceSimulation(nodes)
        .force("link", d3.forceLink(edges).id(node => node.id).distance(e => ring.length ? (e.predicate === "Has dataset" ? 40 : 70) : 145))
        .force("charge", d3.forceManyBody().strength(-360))
        .force("x", d3.forceX(0).strength(0.055))
        .force("y", d3.forceY(0).strength(0.055))
        .force("collide", d3.forceCollide(node => ring.length ? 18 : 15 + Math.max(...node.lines.map(line => line.length)) * 2.8))
        .stop();
    simulation.tick(160);
    // Keep the documents inside the compartment perimeter at the initial fit.
    if (ring.length) {
        const free = nodes.filter(n => n.angle === undefined);
        const extent = d3.max(free, n => Math.hypot(n.x, n.y)) || 1;
        const shrink = Math.min(1, radius * .85 / extent);
        free.forEach(n => { n.x *= shrink; n.y *= shrink; });
    }

    const path = research ? ({source, target}) => `M${source.x},${source.y}L${target.x},${target.y}` : edgePath;
    const links = layer.append("g").selectAll("path").data(edges).join("path")
        .attr("class", edge => research ? `edge ${edge.style}` : edge.predicate === "Labelled" ? "edge tag" : "edge")
        .attr("marker-end", edge => research || edge.predicate === "Labelled" ? null : "url(#network-arrow)")
        .attr("d", path);
    links.append("title").text(edge => edge.predicate);
    const points = layer.append("g").selectAll("a").data(nodes).join("a")
        .attr("class", node => `node ${node.marker}${node.focused ? " focused" : ""}`)
        .attr("href", node => node.id)
        .attr("aria-label", node => `${node.kind} · ${node.label}`)
        .attr("transform", node => `translate(${node.x},${node.y})`);
    points.append("title").text(node => node.label);
    points.append("circle").attr("class", "halo").attr("r", 15);
    const symbols = {paper: d3.symbol().type(d3.symbolCircle).size(79)(),
        dataset: "M-4.5,-4.5h9v9h-9Z", term: "M0,-5l5,5 -5,5 -5,-5Z",
        compartment: d3.symbol().type(d3.symbolCircle).size(254)()};
    symbols["empty-compartment"] = symbols.compartment;
    points.append("path").attr("class", "mark").attr("d", n => research ? symbols[n.marker] || marks[n.marker] : marks[n.marker]);
    if (research) {
        points.filter(n => n.depth > 0).select(".mark").attr("transform", "scale(.72)");
        points.append("text").attr("y", n => n.angle === undefined ? 15 : 4 + Math.sin(n.angle)*13)
            .attr("x", n => n.angle === undefined ? 0 : Math.cos(n.angle)*15)
            .style("text-anchor", n => n.angle === undefined || Math.abs(Math.cos(n.angle)) < .2 ? "middle" : Math.cos(n.angle) > 0 ? "start" : "end")
            .text(n => {
                const label = n.caption || n.label;
                return n.kind === "Compartment" || label.length <= 30 ? label : label.slice(0,29) + "…";
            });
    } else {
        points.append("text").attr("y", 27).selectAll("tspan").data(node => node.lines).join("tspan")
            .attr("x", 0).attr("dy", (_, i) => i ? "1.1em" : 0).text(line => line);
    }
    let highlighted = null;
    let scale = 1;
    function paint() {
        if (!research) return;
        const neighbours = new Set([highlighted]);
        links.attr("opacity", e => {
            const adjacent = e.source === highlighted || e.target === highlighted;
            if (adjacent) { neighbours.add(e.source); neighbours.add(e.target); }
            return highlighted && !adjacent ? .06 : adjacent ? .95 : .55;
        });
        points.attr("opacity", n => !highlighted || neighbours.has(n) ? 1 : .12)
            .attr("transform", n => `translate(${n.x},${n.y}) scale(${1 / scale})`);
        points.select("text").attr("display", n => n.kind === "Compartment" || neighbours.has(n) ||
            scale >= ({paper:.35, dataset:.6, term:.9}[n.marker] ?? .6) ? null : "none");
    }
    if (research) {
        points.on("pointerenter focus", (_,n) => {highlighted = n; paint();})
            .on("pointerleave blur", () => {highlighted = null; paint();});
    }
    const canvas = svg.node();
    let fitted = true;
    let bounds;
    const zoom = d3.zoom().scaleExtent([0.001, 12])
        .extent(() => [[0, 0], [canvas.clientWidth, canvas.clientHeight]])
        .on("start", event => svg.classed("panning", event.sourceEvent?.type === "mousedown"))
        .on("zoom", event => {
            if (event.sourceEvent) fitted = false;
            layer.attr("transform", event.transform);
            scale = event.transform.k;
            paint();
        })
        .on("end", () => svg.classed("panning", false));
    svg.call(zoom).on("dblclick.zoom", null);

    points.call(d3.drag().container(layer.node()).clickDistance(4)
        .on("drag", function (event, node) {
            fitted = false;
            bounds = undefined;
            svg.classed("dragging", true);
            node.x = event.x;
            node.y = event.y;
            d3.select(this).attr("transform", `translate(${node.x},${node.y})`);
            paint();
            links.filter(link => link.source === node || link.target === node).attr("d", path);
        })
        .on("end", () => svg.classed("dragging", false)));

    function fit() {
        const w = canvas.clientWidth, h = canvas.clientHeight;
        if (!w || !h) return;
        bounds ??= research ? {
            x:d3.min(nodes,n => n.x), y:d3.min(nodes,n => n.y),
            width:d3.max(nodes,n => n.x)-d3.min(nodes,n => n.x),
            height:d3.max(nodes,n => n.y)-d3.min(nodes,n => n.y),
        } : layer.node().getBBox();
        const {x, y, width, height} = bounds;
        const k = Math.max(0.001, Math.min(1.35, (w - (ring.length ? Math.min(w * .45,340) : 48)) / (width || 1), (h - 64) / (height || 1)));
        svg.call(zoom.transform, d3.zoomIdentity.translate(w / 2, h / 2)
            .scale(k).translate(-x - width / 2, -y - height / 2));
        fitted = true;
    }
    const controls = d3.select(parentElement.querySelector(".controls"));
    controls.selectAll("button").on("click", function () {
        const action = this.dataset.action;
        if (action === "fit") return fit();
        fitted = false;
        svg.call(zoom.scaleBy, action === "in" ? 1.4 : 1 / 1.4);
    });
    const resize = new ResizeObserver(() => { if (fitted) fit(); });
    function adjustHeight() {
        if (research) container.style.height = Math.max(240, window.innerHeight - container.getBoundingClientRect().top) + "px";
    }
    const header = document.querySelector(".study .graph-heading");
    const headerResize = new ResizeObserver(adjustHeight);
    if (research && header) headerResize.observe(header);
    window.addEventListener("resize", adjustHeight);
    adjustHeight();
    resize.observe(canvas);
    fit();
    return () => {
        resize.disconnect();
        headerResize.disconnect();
        window.removeEventListener("resize", adjustHeight);
        svg.on(".zoom", null);
        controls.selectAll("button").on("click", null);
    };
}
