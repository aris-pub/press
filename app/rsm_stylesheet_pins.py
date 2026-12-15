"""Old RSM papers are served with RSM's stylesheet pinned to one commit.

Papers built with RSM before November 2026 link to the stylesheet on RSM's main branch:

    https://cdn.jsdelivr.net/gh/aris-pub/rsm@main/braiid/braiid.css

Every change to that file restyled them, and by December 2026 they looked broken. RSM now
writes the stylesheet into the paper, so no new paper has this link.

For each paper listed here, Press swaps the branch for the commit that last changed the
stylesheet before the paper was created. The swap happens as the paper is served. The
stored file, its content hash, the DOI deposit and the download are never changed.
"""

_RSM_ON_MAIN = b"https://cdn.jsdelivr.net/gh/aris-pub/rsm@main/"
_RSM_AT_COMMIT = b"https://cdn.jsdelivr.net/gh/aris-pub/rsm@%s/"

# url_hash of the paper -> RSM commit. Each one was rendered with its commit and checked
# by eye on 15 December 2026.
PINNED_RSM_COMMITS: dict[str, str] = {
    # Damped Harmonic Oscillators (example), created 19 February 2026
    "5ad25f0c0d6c": "b0c5db47372a1e9c4c6457ecd2cf349e5b0a3efc",
    # GLEE, created 17 March 2026
    "9bf73ea5ee86": "e86e5cda56b8531ae05cac6da4bfa90289878d7b",
    # The Cost of Representing Higher-Order Dynamics, created 25 March 2026
    "74f8605ec05c": "75bdc9ce76f8eff7ee2d3fe0679950ad418159a6",
    # The rich are loopy, v1 and v2, created 1 June 2026
    "413669028f65": "6c511b2b0be26392ce9c81f6058d650d0d847493",
    "d777d2bda4b2": "6c511b2b0be26392ce9c81f6058d650d0d847493",
    # Turan's theorem, from edges to eigenvalues, created 31 August 2026
    "a53f35091073": "e56da16418ec8cbea5b516deda8faf715a3c0803",
}


def pin_rsm_stylesheet(html: bytes, url_hash: str | None) -> bytes:
    """Return the paper with RSM's main branch swapped for the paper's pinned commit.
    Papers that are not listed come back unchanged."""
    commit = PINNED_RSM_COMMITS.get(url_hash)
    if commit is None:
        return html
    return html.replace(_RSM_ON_MAIN, _RSM_AT_COMMIT % commit.encode())
