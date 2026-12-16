"""Press's example papers. They have made-up authors, so they are listed on the home
page but left out of the sitemap and marked noindex on their pages. Google Scholar
includes a site only if it holds "primarily scholarly articles".
"""

# Curated "Example scrolls" band shown under the hero. This is an editorial list,
# not a DB query: each entry previews the scroll's real content (a live figure,
# its code, or its typeset math) via a captured static image. Driving it from a
# fixed list means the band renders identically in every environment, including
# preview deploys where the large example HTML is skipped by the seed size cap.
# The first entry renders as the wide lead card. Links point to the live scrolls.
EXAMPLE_SCROLLS = [
    {
        "title": "Damped Harmonic Oscillators: Three Characteristic Regimes",
        "authors": "Dr. Henry Jekyll, Elizabeth Bennet",
        "href": "/2026/example-damped-harmonic-oscillators-three-characteristic",
        "image": "damped.png",
        "hint": "Drag the damping and watch both plots respond",
        "is_lead": True,
    },
    {
        "title": "Interactive Analysis of the Iris Dataset",
        "authors": "Sherlock Holmes, Alice Liddell",
        "href": "/2026/example-interactive-analysis-iris-dataset",
        "image": "iris.png",
        "hint": "Hover and zoom the points",
        "is_lead": False,
    },
    {
        "title": "Graph Traversal Algorithms: BFS and DFS",
        "authors": "Dorothy Gale, Huckleberry Finn",
        "href": "/2026/example-graph-traversal-algorithms-bfs-dfs",
        "image": "graph_traversal.png",
        "hint": "Read the BFS and DFS code",
        "is_lead": False,
    },
    {
        "title": "The Spectral Theorem for Symmetric Matrices",
        "authors": "Dr. Victor Frankenstein, Captain Nemo",
        "href": "/2026/example-spectral-theorem-symmetric-matrices",
        "image": "spectral.png",
        "hint": "Read the proof",
        "is_lead": False,
    },
]

EXAMPLE_PATHS = frozenset(example["href"] for example in EXAMPLE_SCROLLS)


def is_example(scroll) -> bool:
    return f"/{scroll.publication_year}/{scroll.slug}" in EXAMPLE_PATHS
