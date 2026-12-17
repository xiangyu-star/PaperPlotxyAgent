"""Locate cited data tables in a JATS article. A citation is not evidence of file contents."""
from __future__ import annotations

from collections import Counter
import re

from tools.repo_scanner import figure_key


_XLINK = "{http://www.w3.org/1999/xlink}href"
_SKIP = {"ref-list", "bibliography", "bib-reference", "sub-article", "response", "related-article"}
_ATTACH = {"supplementary-material", "supplementary-file", "supplemental-material", "supplemental-file"}
_GENERIC = frozenset("""
    supplementary supplemental supplement material data table tables figure figures extended results source
    using shown comparison compared between differences control groups group including each among with from
    different significantly significant analysis values performed panel levels cells samples study relative
    mean median error bars reported related were these those their that this there which number indicated
    before after both higher lower under plot plots expression genes only test analyses also based against
""".split())


def table_name(name):
    """Only a plain, exact archive member can be matched across catalogues."""
    return (isinstance(name, str) and 1 <= len(name) <= 220 and name.isprintable()
            and name == name.strip() and not re.search(r"[\\/:?#%]", name)
            and not name.startswith(".") and bool(re.search(r"\.(?:xlsx?|xlsm|ods|csv|tsv)(?:\.gz)?$", name, re.I)))


def citation_identity(root):
    """Bind index lookups to the article itself, never to an ID in a cited paper."""
    meta = root.findall("front/article-meta")
    if len(meta) != 1:
        return {}
    ids = meta[0].findall("article-id")
    dois = [_text(el) for el in ids if el.get("pub-id-type") == "doi"]
    if len(dois) != 1:
        return {}
    result = {"doi": dois[0]}
    numbers = {_text(el).upper().removeprefix("PMC") for el in ids if el.get("pub-id-type") in {"pmc", "pmcid"}}
    if not numbers:
        return result
    if len(numbers) != 1 or not re.fullmatch(r"[1-9]\d{0,11}", number := numbers.pop()):
        return {}
    pmcid = "PMC" + number
    versions = {_text(el) for el in ids if el.get("pub-id-type") == "pmcid-ver"}
    if versions:
        if len(versions) != 1 or not (v := re.fullmatch(pmcid + r"\.([1-9]\d{0,6})", versions.pop())):
            return {}
        result["version"] = v[1]
    return {**result, "pmcid": pmcid}


def _text(node):
    return " ".join("".join(node.itertext()).split())


def _tokens(text):
    result = {}
    for word in re.findall(r"(?<!\w)[A-Za-z][A-Za-z0-9]{2,34}(?!\w)", text):
        key = word.lower()
        if key in _GENERIC:
            continue
        identifier = any(c.isdigit() or c.isupper() for c in word[1:])
        if identifier or len(word) >= 5:
            result[key] = max(result.get(key, 0), 3 if identifier else 1)
    return result


def _parts(node, *, split_panels=False):
    """Flatten prose once, retaining character offsets even for repeated xref labels."""
    pieces, links, panels = [], [], []
    stack = [node]
    size = 0
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            pieces.append(item)
            size += len(item)
            continue
        if item is not node and item.tag in _SKIP | _ATTACH | {"fig", "table-wrap", "article"}:
            continue
        if item is not node and item.tag in {"title", "p"}:
            pieces.append("\n")
            size += 1
        if item.tag == "xref":
            links.append((size, item))
        elif split_panels and item.tag in {"bold", "strong", "b"}:
            plain = _text(item).strip("()., :[]").lower()
            if re.fullmatch(r"[a-z]", plain):
                panels.append((size, plain))
        for child in reversed(item):
            if child.tail:
                stack.append(child.tail)
            stack.append(child)
        if item.text:
            stack.append(item.text)
    return "".join(pieces), links, panels


def _panel(caption, panel):
    text, links, markers = _parts(caption, split_panels=True)
    if not panel or not markers:
        return text, links, not panel, text
    # Parenthetical cross-references like "(b)" in the legend are not headings.
    first = len(text) - len(text.lstrip())
    markers = [(pos, label) for pos, label in markers
               if pos == first or re.search(r"[.!?:\n]\s*$", text[max(0, pos-10):pos])]
    sections = [(i, start) for i, (start, label) in enumerate(markers)
                if label == panel and not re.match(r"[a-z][,–—-]\s*[a-z][,–—-]", text[start:start+12], re.I)]
    if len(sections) != 1:
        return "", [], False, ""
    i, start = sections[0]
    end = markers[i+1][0] if i+1 < len(markers) else len(text)
    return text[:markers[0][0]] + " " + text[start:end], [
        (pos-start, ref) for pos, ref in links if start <= pos < end], True, text[start:end]


def _context(text, pos, link):
    before, after = text[max(0, pos-350):pos], text[pos+len(_text(link)):pos+len(_text(link))+190]
    # A reference to another paper's table may be marked up as a local xref.
    if (re.search(r"(?:previous|prior|earlier|another|published|original|their)\s+(?:\w+\s+)?$", before, re.I)
            or re.match(r"\s*(?:of|from|in|by)\s+(?:(?:a|the|our)\s+)?(?:previous|prior|earlier|another|published|ref\.|"
                        r"\w+ et al\b)", after, re.I)):
        return ""
    if len(before) > 205:
        before = before[-205:].partition(" ")[2]
    if len(after) > 90:
        after = after[:90].rpartition(" ")[0]
    return " ".join((before + _text(link) + after).split())[:340]


def table_citations(root, targets, target):
    """Return short same-article search leads without upgrading matches_figure or making URLs."""
    if not target or len(targets) != 1 or root.tag != "article":
        return []
    fig, = targets
    caption = fig.find("caption")
    if caption is None:
        return []
    nodes = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.tag not in _SKIP and (node is root or node.tag != "article"):
            nodes.append(node)
            stack.extend(reversed(node))
    if fig not in nodes:
        return []
    ids = Counter(node.get("id") for node in nodes if node.get("id"))
    files, labels = {}, {}
    for node in nodes:
        rid = node.get("id")
        if node.tag not in _ATTACH or not rid or ids[rid] != 1:
            continue
        names = {el.get(_XLINK) or el.get("href") for el in node.iter()
                 if el is node or el.tag in {"media", "file"}}
        names.discard(None)
        if len(names) == 1 and table_name(name := next(iter(names))):
            files[rid] = name
            labels[rid] = _text(node)
    if not files:
        return []
    # PMC can repeat an identical attachment in its generated data section.
    # Do not merge competing labels, spelling variants or ambiguous IDs.
    variants = {}
    for rid, name in files.items():
        variants.setdefault(name.casefold(), set()).add((name, labels[rid] or rid))
    text, links, specific, section = _panel(caption, target[2])
    terms = _tokens(text)
    section_terms = _tokens(section)
    ranked = {}
    fid = fig.get("id")
    whole_figure = {}
    for p in caption.findall("p"):
        refs = list(p.iter("xref"))
        if len(refs) == 1 and re.fullmatch(r"(?:source|underlying)[ -]+data[.:\s]*", _text(p), re.I):
            whole_figure[refs[0]] = _text(p)

    def record(prose, refs, *, in_caption=False, figure_level=False):
        for pos, link in refs:
            rid = link.get("rid")
            if (rid not in files or len(variants[files[rid].casefold()]) != 1
                    or link.get("ref-type") not in {None, "media", "supplementary-material", "supplemental-material"}
                    or (link in whole_figure and not figure_level)):
                continue
            context = _context(prose, pos, link)
            if not context:
                continue
            direct = in_caption and specific and not figure_level
            if not in_caption:
                near = [(abs(p-pos), p, el) for p, el in refs if el.get("ref-type") == "fig" and abs(p-pos) <= 110]
                if near:
                    other = min(near, key=lambda t: (t[0], t[1]))[2]
                    if fid and ids[fid] == 1 and other.get("rid") == fid:
                        key = figure_key(_text(other))
                        if key and key[2] and target[2] and key[2] != target[2]:
                            continue
                        direct = key == target
            overlap = _tokens(context).keys() & terms.keys()
            weight = sum(terms[k] for k in overlap)
            if not direct and not figure_level and (len(overlap) < 2 or weight < 4 or not overlap.intersection(section_terms)):
                continue
            basis = "panel_citation" if direct else ("figure_citation" if figure_level else "shared_terms")
            rank = (int(direct), int(figure_level), weight, len(overlap))
            name = files[rid]
            if name not in ranked or rank > ranked[name][0]:
                ranked[name] = (rank, {"name": name, "xref": rid[:80], "basis": basis,
                                       "citation_label": _text(link)[:100],
                                       "context": context, "status": "candidate"})

    for link, prose in whole_figure.items():
        record(prose, [(0, link)], in_caption=True, figure_level=True)
    if specific:
        record(section, links, in_caption=True)
    body = root.find("body")
    if body is not None:
        stack = [body]
        while stack:
            node = stack.pop()
            if node.tag == "p":
                prose, refs, _ = _parts(node)
                record(prose, refs)
            elif node.tag not in _SKIP | _ATTACH | {"fig", "table-wrap", "article"}:
                stack.extend(reversed(node))
    return [item for _, item in sorted(ranked.values(), key=lambda t: t[0], reverse=True)[:4]]
