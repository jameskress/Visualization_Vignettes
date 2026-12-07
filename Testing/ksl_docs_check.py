#!/usr/bin/env python3
#
# Visualization Vignettes
#
# ksl_docs_check.py -- do the READMEs the KSL user docs include still render?
#
#   python3 Testing/ksl_docs_check.py             # exit 1 on any problem
#   python3 Testing/ksl_docs_check.py --keep DIR  # also keep the built HTML
#
# The KAUST Supercomputing Lab's user documentation (github.com/kaust-rccl/
# ksl-docs, docs/source/soft_env/visualization) does not copy our pages. On
# every build it clones this repository's master and includes some of its
# README files through MyST, so a README edit goes live at KSL's next rebuild
# with no change on their side. That is the point: one copy of the text. The
# cost is that nobody sees the KSL rendering before it is public, and GitHub
# and Sphinx do not agree on links. In Dec 2026 the live ParaView page had six
# dead links and the VisIt page one.
#
# WHICH LINKS WORK IN BOTH PLACES
#
#   * Links within the page ("[Setup](#kaust-ibex-setup)"): none, reliably.
#     KSL's live build ran an older MyST (docutils 0.18.1), which passes the
#     "#..." through as a plain link: it works only when GitHub's slug and
#     docutils' id happen to agree, and not for "Generic / Local Setup"
#     (GitHub: #generic--local-setup, docutils: #generic-local-setup) or
#     "1. Custom Python Environments" (GitHub keeps the "1"). A fresh install
#     of ksl-docs' own requirements (their Docker image, Dec 2026) gets MyST
#     3, which treats every "#..." as a cross-reference and, with no
#     myst_heading_anchors in KSL's conf.py, finds none of them. MyST's own
#     "(label)=" targets would work there but show up as literal text on
#     GitHub. So the included pages carry no in-page links: GitHub and the
#     KSL theme each draw the page outline themselves.
#   * Links relative to the README ("../README.md", "./Special_Use_Cases/"):
#     they resolve on GitHub, but on the KSL page MyST looks for a document
#     of that name, finds none, and leaves plain text.
#   * Absolute links (https://github.com/jameskress/Visualization_Vignettes/
#     blob/master/...): work in both. This script checks that the file they
#     name exists here, and that a "#anchor" on a Markdown file matches one
#     of its headings by GitHub's rules, since that is where they open.
#
# WHAT IT CHECKS
#
#   It rebuilds the included files the way ksl-docs does: the Sphinx and MyST
#   versions its requirements resolve to (pinned in .github/workflows/
#   ksl-docs-check.yml), the same include directives, the same relative
#   layout under _collections/visualization_vignettes. Then:
#
#   1. every Sphinx warning about an included file is a failure;
#   2. every in-page link (href="#x") in the HTML has a matching id;
#   3. no link is left as an unresolved "xref myst" span;
#   4. no raw HTML link (<a href>, <img src>) is relative, parsed with the
#      markdown-it-py MyST uses, so code examples are told apart exactly;
#   5. every absolute link into this repository names a file that exists,
#      and its #anchor, if any, matches a heading there.
#
# INCLUDED below must match the include lines in ksl-docs. When KSL changes
# theirs, change it here in the same PR, or this checks the wrong thing.
#
import argparse
import html.parser
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

REPO_URL = "https://github.com/jameskress/Visualization_Vignettes"

# KSL page name -> (file in this repository, extra include options). The
# options are the lines that follow `:parser: myst_parser.sphinx_` in the
# ksl-docs .rst file, verbatim.
#
# The marker is an HTML comment in the file, so it shows on neither page.
# Moving it moves what KSL shows; renaming it breaks the KSL build, which
# this check then reports as a Sphinx error. A part that starts below the
# file's title cannot be included this way (MyST warns that the headings no
# longer start at H1), which is why the in situ overview is its own file.
KSL_END = "<!-- ksl-docs: end of the part the KSL user docs include (:end-before:) -->"
INCLUDED = {
    "bestpractices_visualization": ("Where_To_Visualize.md", []),
    "paraview_overview": (
        "ParaView_Vignettes/README.md",
        [":end-before: " + KSL_END],
    ),
    # ksl-docs' visit_overview.rst gains this :end-before: after #241 merges;
    # until then KSL shows the whole file, which passes this check too.
    "visit_overview": (
        "VisIt_Vignettes/README.md",
        [":end-before: " + KSL_END],
    ),
    "insitu_overview": ("In_Situ_Vignettes/In_Situ_At_KAUST.md", []),
}

# The parts of ksl-docs' conf.py that change how an included file renders.
# The theme, analytics and the collections themselves do not. The
# exclude_patterns line is ours (Dec 2026 ksl-docs has none and builds every
# Markdown file in our clone as a page; adding it is proposed to KSL): it
# changes which pages exist, not how an included file renders.
CONF_PY = """\
project = "ksl-docs include check"
extensions = ["myst_nb"]
nb_execution_mode = "off"
highlight_language = "bash"
highlight_options = {"stripall": True}
exclude_patterns = ["_collections"]
rst_prolog = '''
.. include:: <s5defs.txt>

'''
"""


def page_rst(name, path, options):
    # The same shape as ksl-docs: a title, then the include, two levels below
    # docs/source (soft_env/visualization), reaching ../../_collections.
    lines = [
        "=" * 40,
        name,
        "=" * 40,
        "",
        ".. include:: ../../_collections/visualization_vignettes/" + path,
        "   :parser: myst_parser.sphinx_",
    ]
    lines += ["   " + opt for opt in options]
    return "\n".join(lines) + "\n"


class Links(html.parser.HTMLParser):
    """In-page hrefs, ids, and unresolved MyST cross-references."""

    def __init__(self):
        super().__init__()
        self.hrefs = []
        self.ids = set()
        self.dead_xrefs = []
        self._xref_depth = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        href = attrs.get("href") or ""
        if tag == "a" and href.startswith("#") and len(href) > 1:
            self.hrefs.append(href[1:])
        if tag == "span":
            classes = (attrs.get("class") or "").split()
            if self._xref_depth:
                self._xref_depth += 1
            elif "xref" in classes and "myst" in classes:
                self._xref_depth = 1
                self.dead_xrefs.append("")

    def handle_endtag(self, tag):
        if tag == "span" and self._xref_depth:
            self._xref_depth -= 1

    def handle_data(self, data):
        if self._xref_depth:
            self.dead_xrefs[-1] += data


def check_html(path):
    parser = Links()
    with open(path, encoding="utf-8") as handle:
        parser.feed(handle.read())
    problems = []
    for href in sorted(set(parser.hrefs)):
        if href not in parser.ids:
            problems.append("link to #%s goes nowhere on the KSL page" % href)
    for text in parser.dead_xrefs:
        problems.append("link %r is left as plain text on the KSL page" % text.strip())
    return problems


# MyST directives whose body is code, not Markdown: their HTML is shown, not
# rendered. Every other directive ({note}, {warning}, ...) holds Markdown.
CODE_DIRECTIVES = {"code", "code-block", "code-cell", "sourcecode", "literalinclude"}


def raw_html_chunks(markdown):
    """The raw HTML a Markdown text renders, as MyST sees it: html_block and
    html_inline tokens, the bodies of {raw} html directives, and the same
    again inside any other directive, whose body MyST parses as Markdown."""
    from markdown_it import MarkdownIt

    chunks = []
    for token in MarkdownIt("commonmark").parse(markdown):
        if token.type == "html_block":
            chunks.append(token.content)
        for child in token.children or []:
            if child.type == "html_inline":
                chunks.append(child.content)
        directive = re.match(r"\{([^}]+)\}\s*(.*)", token.info.strip())
        if token.type == "fence" and directive:
            name, args = directive.group(1).strip(), directive.group(2)
            # A directive body may open with ":option: value" lines.
            body = re.sub(r"\A(?:[ \t]*:[\w-]+:.*\n)+", "", token.content)
            if name == "raw":
                if "html" in args.split():
                    chunks.append(body)
            elif name not in CODE_DIRECTIVES:
                chunks += raw_html_chunks(body)
    return chunks


class RawLinks(html.parser.HTMLParser):
    """href and src values in raw HTML, quoted or not. Attribute names must
    match exactly (data-href is not a link); comments are skipped."""

    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        self.urls += [
            value for name, value in attrs if name in ("href", "src") and value
        ]

    handle_startendtag = handle_starttag


def check_raw_html(path):
    """Relative href/src in raw HTML: dead on the KSL page (MyST passes raw
    HTML through untouched) and against the rule of one kind of link.

    The file is parsed with markdown-it-py, the parser MyST is built on and
    installed with it, so what counts as raw HTML rather than a code example
    is decided as on the KSL page; the HTML itself goes through Python's
    HTML parser, so attribute quoting and case do not matter.
    """
    with open(os.path.join(ROOT, path), encoding="utf-8") as handle:
        chunks = raw_html_chunks(handle.read())
    parser = RawLinks()
    for chunk in chunks:
        parser.feed(chunk)
        parser.close()
        parser.reset()
    problems = []
    for url in parser.urls:
        if not re.match(r"(?i)([a-z][a-z0-9+.-]*:|#|//)", url.strip()):
            problems.append(
                "raw HTML link %r is relative: it is dead on the KSL page" % url
            )
    return problems


def outside_fences(markdown):
    """The lines of a Markdown text, with None for each line of a code fence.

    A fence closes only on the same character, at least as long, with nothing
    else on the line (CommonMark).
    """
    fence = None  # (char, length) of the open fence
    for line in markdown.splitlines():
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fence:
            if (
                marker
                and marker.group(1)[0] == fence[0]
                and len(marker.group(1)) >= fence[1]
                and not line.strip().strip(fence[0])
            ):
                fence = None
            yield None
        elif marker and not (marker.group(1)[0] == "`" and "`" in line[marker.end() :]):
            # A backtick fence's info string cannot hold a backtick.
            fence = (marker.group(1)[0], len(marker.group(1)))
            yield None
        else:
            yield line


def github_slugs(markdown):
    """Heading anchors as GitHub makes them, for a Markdown file's text.

    ATX headings ("## Text"), Setext headings (text over === or ---) and
    explicit HTML anchors (<a id="x">, <a name="x">), outside code fences.
    Repeats are numbered as github-slugger does: every generated id counts as
    taken, so "Setup", "Setup", "Setup-1" give setup, setup-1, setup-1-1.
    """
    slugs = set()
    seen = {}
    previous = ""

    def add(text):
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [t](url) -> t
        text = re.sub(r"<[^>]+>", "", text)  # inline HTML
        text = text.replace("`", "").replace("*", "")
        slug = original = re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(
            " ", "-"
        )
        if slug in seen:
            while slug in seen:
                seen[original] += 1
                slug = "%s-%d" % (original, seen[original])
        seen[slug] = 0
        slugs.add(slug)

    for line in outside_fences(markdown):
        if line is None:
            previous = ""
            continue
        for anchor in re.findall(
            r"""<a\s[^>]*\b(?:id|name)\s*=\s*["']([^"']+)""", line, re.IGNORECASE
        ):
            slugs.add(anchor)
        atx = re.match(r"^#{1,6}\s+(.*?)\s*#*\s*$", line)
        if atx:
            add(atx.group(1))
        elif previous.strip() and re.match(r"^(=+|-+)\s*$", line):
            # Setext: the line before is the heading. A "---" after a blank
            # line is a rule, not a heading, hence previous.strip().
            add(previous)
        previous = line if not atx else ""
    return slugs


def check_repo_links(path):
    """Absolute links into this repository: the file exists, the anchor too."""
    with open(os.path.join(ROOT, path), encoding="utf-8") as handle:
        text = handle.read()
    pattern = (
        re.escape(REPO_URL)
        + r"/(?:blob|tree)/master/([^)\s#?<>\"']*)(\?[^)\s#>\"']*)?(#[^)\s>\"']*)?"
    )
    problems = []
    for match in re.finditer(pattern, text):
        target = urllib.parse.unquote(match.group(1)).rstrip("/")
        anchor = match.group(3)  # group 2 is a ?query, which GitHub ignores
        full = os.path.join(ROOT, target)
        if not os.path.exists(full):
            problems.append("link to %s: no such file in the repository" % target)
            continue
        if anchor and target.endswith(".md"):
            with open(full, encoding="utf-8") as handle:
                slugs = github_slugs(handle.read())
            if urllib.parse.unquote(anchor[1:]) not in slugs:
                problems.append(
                    "link to %s%s: no such heading there" % (target, anchor)
                )
    return problems


def build(workdir):
    source = os.path.join(workdir, "source")
    pages = os.path.join(source, "soft_env", "visualization")
    os.makedirs(pages)
    os.makedirs(os.path.join(source, "_collections"))
    # A symlink, not a copy: relative paths in the files then resolve, or
    # fail to, exactly as they do in KSL's clone.
    os.symlink(ROOT, os.path.join(source, "_collections", "visualization_vignettes"))
    with open(os.path.join(source, "conf.py"), "w") as handle:
        handle.write(CONF_PY)
    toc = ["Index", "=====", "", ".. toctree::", ""]
    for name, (path, options) in INCLUDED.items():
        with open(os.path.join(pages, name + ".rst"), "w") as handle:
            handle.write(page_rst(name, path, options))
        toc.append("   soft_env/visualization/" + name)
    with open(os.path.join(source, "index.rst"), "w") as handle:
        handle.write("\n".join(toc) + "\n")
    out = os.path.join(workdir, "html")
    cmd = [sys.executable, "-m", "sphinx", "-b", "html", "-q", "-E", source, out]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return result, out


def main():
    ap = argparse.ArgumentParser(
        description="Render the files the KSL user docs include, as ksl-docs"
        " does, and report links that break there."
    )
    ap.add_argument("--keep", help="copy the built HTML into this directory")
    args = ap.parse_args()

    problems = []
    workdir = tempfile.mkdtemp(prefix="ksl-docs-check-")
    try:
        result, out = build(workdir)
        for line in result.stderr.splitlines():
            if "WARNING" in line or "ERROR" in line:
                problems.append("sphinx: " + line.replace(workdir, "<build>"))
        if result.returncode != 0 and not problems:
            problems.append("sphinx-build failed:\n" + result.stderr)
        for name, (path, _) in INCLUDED.items():
            page = os.path.join(out, "soft_env", "visualization", name + ".html")
            if not os.path.exists(page):
                problems.append("%s: the KSL page %s was not built" % (path, name))
                continue
            problems += ["%s: %s" % (path, p) for p in check_html(page)]
        if args.keep:
            shutil.copytree(out, args.keep, dirs_exist_ok=True)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    for path, _ in INCLUDED.values():
        problems += ["%s: %s" % (path, p) for p in check_raw_html(path)]
        problems += ["%s: %s" % (path, p) for p in check_repo_links(path)]

    if problems:
        print("\n".join(problems))
        print(
            "\n%d problem(s). The KSL user docs include these files from master."
            " Use no in-page (#...) or relative links in them; write"
            " %s/blob/master/<path> instead. The header of"
            " Testing/ksl_docs_check.py says why." % (len(problems), REPO_URL)
        )
        return 1
    print("ok: %d included files render cleanly for the KSL docs" % len(INCLUDED))
    return 0


if __name__ == "__main__":
    sys.exit(main())
