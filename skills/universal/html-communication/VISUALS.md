# Visuals

Add a visual only when it makes the point faster than prose. If a visual needs a paragraph to explain it, redraw it. Mix the kinds below so every page doesn't look the same.

Everything stays inline: no chart or diagram library loads in the page.

## Tables

The default for any comparison. Right-align numbers with `font-variant-numeric: tabular-nums`. Show status as color plus a word or symbol (`✓ Pick`), never color alone.

## Charts

Hand-write them. A bar chart is a CSS grid of `<div>`s with `width: N%`. A line chart is an inline `<svg>` with a `viewBox`, `preserveAspectRatio="none"`, `<polyline>`s, and `vector-effect: non-scaling-stroke` so lines stay thin when stretched.

- Give the chart a fixed pixel height, such as `height: 160px`. Never `vh`.
- Keep text and dots in HTML outside a `preserveAspectRatio="none"` SVG. Inside it they stretch.
- One series per `--chart-N` color, with a hex fallback. Label it: a small legend, or the value next to each bar.
- Put the numbers in `aria-label` on the chart (`role="img"`), or in a table below it.
- Label what the axis ends mean and the date range, with absolute dates.

## Diagrams

Use Mermaid for graph-shaped things: dependencies, call flow, sequences, state. Draw by hand with `<div>`s or SVG when Mermaid's layout fights you, or for before/after shapes Mermaid can't weight right (a thick "deep" box, stacked layers).

Render Mermaid to SVG before building the page, then paste the SVG inline. Don't load Mermaid in the page: previews screenshot on load, before it finishes drawing.

```sh
cd "$(mktemp -d)"
echo '{"fontFamily":"system-ui, sans-serif","theme":"neutral","sequence":{"mirrorActors":false}}' > mmd.json
npx -y -p @mermaid-js/mermaid-cli mmdc -c mmd.json -i c1.mmd -o c1.svg -b transparent -I c1
```

- **`fontFamily` is required.** Without it, each SVG embeds a 167 KB font.
- **Give every diagram its own `-I` id.** Shared ids make diagrams restyle each other.
- **"Could not find chrome-headless-shell":** point it at an installed Chrome. Write `{"executablePath": "<path to Chrome>"}` to `pp.json` and add `-p pp.json`. Or run `npx puppeteer browsers install chrome-headless-shell` once.
- Prefer `flowchart TD` for more than three nodes in a row. Wide diagrams shrink to unreadable text at phone width.
- Color a node with `classDef`, such as `classDef leak stroke:#dc2626`, or a `style` line. Edge colors don't survive the theme CSS below.

Mermaid's colors are fixed for a light page. Add this CSS and wrap each diagram in `class="mmd"`, so it follows the theme:

```css
.mmd svg { max-width: 100%; height: auto; }
.mmd :is(text, tspan) { fill: var(--foreground, CanvasText) !important; }
.mmd :is(span, p, div) { color: var(--foreground, CanvasText) !important; background: none !important; }
.mmd :is(.node, .cluster, .statediagram-cluster, .actor, .note) :is(rect, circle, ellipse, polygon, path),
.mmd :is(rect.actor, rect.note, .labelBox) { fill: var(--card, Canvas) !important; stroke: var(--border, GrayText) !important; }
.mmd :is(.flowchart-link, .transition, .messageLine0, .messageLine1, .actor-line, .loopLine) { stroke: var(--muted-foreground, GrayText) !important; }
.mmd :is(.marker, marker path, .arrowheadPath) { fill: var(--muted-foreground, GrayText) !important; stroke: var(--muted-foreground, GrayText) !important; }
.mmd .edgeLabel, .mmd .edgeLabel p, .mmd .labelBkg { background: var(--background, Canvas) !important; }
```

## Image collages

A CSS grid: `grid-template-columns: repeat(auto-fill, minmax(160px, 1fr))`. Each image is a `<figure>` with alt text and a short `<figcaption>`. Use `object-fit: cover` and a fixed height so rows line up.

- **In T3:** use the absolute file path as `src`. T3 embeds the image when it renders the page, so the path never reaches the viewer. Don't resize the image.
- **Anywhere else, or when the file will be shared:** embed each image as a data URI. Shrink a copy first (`sips -Z 800 in.png --out /tmp/small.png` on Mac) to stay under 512 KB.

## Before / after

Two columns that stack on a phone: `grid-template-columns: repeat(auto-fit, minmax(280px, 1fr))`. Same scale and style on both sides, so the difference is the only thing that changes. Caption each side with one line on what changed.
