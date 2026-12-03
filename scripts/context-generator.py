#!/usr/bin/env python3
"""Generate the DFC JSON-LD context from the ontology RDF/XML file.

The ontology is the source of truth. Everything below is read from the input
RDF and nothing is hard-coded:

  - context aliases: the ``xmlns:`` prefix declarations
  - ontology and taxonomy versions: ``owl:versionInfo`` and ``dcterms:requires``
  - business object properties: ``owl:ObjectProperty`` IRIs

Serialisation-only prefixes (``owl``, ``rdf``, ``xml``, ``xsd``, ``xsp``,
``protege``, ``swrl``, ``swrlb``, ``vann``) are never exposed in the context.
Adding a new prefix to ``src/DFC_BusinessOntology.rdf`` therefore makes it
appear in the generated context automatically.

Release-version segments are applied at generation time:

  - ``.../ontology/src/...``  -> ``.../ontology/v<onto>/src/...`` (https)
  - ``.../taxonomies/...``    -> ``.../taxonomies/v<taxo>/...``
  - other ``.../ontology/...`` keep their version and switch to https

Usage:
    python3 scripts/context-generator.py INPUT.rdf OUTPUT.json
        [ONTO_VERSION [TAXO_VERSION]]

Example:
    python3 scripts/context-generator.py \
        src/DFC_BusinessOntology.rdf context/context_2.0.1.json
"""

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
OWL = "{http://www.w3.org/2002/07/owl#}"
TERMS = "{http://purl.org/dc/terms/}"

# Prefixes that describe how the ontology is serialised rather than vocabulary
# usable in instance data. Never exposed in the context.
INTERNAL_PREFIXES = frozenset(
    {"owl", "rdf", "xml", "xsd", "xsp", "protege", "swrl", "swrlb", "vann"}
)

# Presentation order for the aliases the context already publishes. Any newly
# declared prefix is appended afterwards in declaration order.
ALIAS_ORDER = (
    "rdfs",
    "skos",
    "dfc",
    "dc",
    "dfc-b",
    "dfc-t",
    "dfc-m",
    "dfc-pt",
    "dfc-f",
    "dfc-v",
    "ontosec",
)

# Properties from the imported technical ontology. They are not declared in
# this RDF, so they cannot be discovered from the input.
TECHNICAL_PROPERTIES = ("represent", "hasPivot", "hostedBy", "owner")

VERSION_PATTERN = r"[0-9]+(?:\.[0-9]+)*"
VERSION_RE = re.compile(VERSION_PATTERN)
SEGMENT_VERSION_RE = re.compile(rf"/v(?:{VERSION_PATTERN})/")


@dataclass(frozen=True)
class Metadata:
    ontology_iri: str
    version: str | None
    imports: list[str]
    requires: list[str]
    object_properties: list[str]
    prefixes: dict[str, str]


def parse_metadata(path: Path) -> Metadata:
    """Read namespace declarations, ontology metadata and object properties."""
    prefixes: dict[str, str] = {}
    root = None
    for event, payload in ET.iterparse(path, events=("start", "start-ns")):
        if event == "start-ns":
            prefix, uri = payload
            prefixes.setdefault(prefix, uri)
        elif root is None:
            root = payload

    if root is None:
        raise ValueError(f"{path}: no root element found")

    ontology = root.find(OWL + "Ontology")
    if ontology is None:
        raise ValueError(f"{path}: no owl:Ontology element found")

    ontology_iri = ontology.get(RDF + "about")
    if not ontology_iri:
        raise ValueError(f"{path}: owl:Ontology has no rdf:about IRI")

    version = (ontology.findtext(OWL + "versionInfo") or "").strip() or None
    imports = [
        resource
        for element in ontology.findall(OWL + "imports")
        if (resource := element.get(RDF + "resource"))
    ]
    requires = [
        text
        for element in ontology.findall(TERMS + "requires")
        if (text := (element.text or "").strip())
    ]
    object_properties = [
        iri
        for element in root.findall(".//" + OWL + "ObjectProperty")
        if (iri := element.get(RDF + "about"))
    ]

    return Metadata(
        ontology_iri=ontology_iri.rstrip("#"),
        version=version,
        imports=imports,
        requires=requires,
        object_properties=object_properties,
        prefixes=prefixes,
    )


def force_https(iri: str) -> str:
    """Use https for ontology aliases while preserving any trailing '#'."""
    if iri.startswith("http://"):
        return "https://" + iri[len("http://") :]
    return iri


def versioned_document(url: str, version: str, anchor: str) -> str:
    """Insert or replace a ``/v<version>/`` segment after ``anchor``."""
    root, separator, fragment = url.partition("#")
    root = SEGMENT_VERSION_RE.sub("/", root)
    root, replaced = re.subn(
        re.escape(anchor), f"{anchor}v{version}/", root, count=1
    )
    if replaced == 0:
        raise ValueError(
            f"cannot insert a version into {url!r}: expected a {anchor!r} segment"
        )
    return root + separator + fragment


def resolve_iri(iri: str, onto_version: str, taxo_version: str) -> str:
    """Apply the release-version segment and scheme policy to a prefix IRI."""
    document, separator, fragment = iri.partition("#")
    if "/ontology/src/" in document:
        document = versioned_document(document, onto_version, "/ontology/")
    elif "/taxonomies/" in document:
        document = versioned_document(document, taxo_version, "/taxonomies/")
    if "/ontology/" in document:
        document = force_https(document)
    return document + separator + fragment


def document_identity(iri: str) -> tuple[str, str]:
    """Document identity with scheme and version segment ignored.

    The RDF/XML namespace declaration and the entity IRIs disagree on
    http/https (and released IRIs may carry a /vX/ segment), so match exactly
    on host + path.
    """
    root = iri.split("#", 1)[0]
    parts = urlsplit(root)
    path = SEGMENT_VERSION_RE.sub("/", parts.path)
    return (parts.netloc.lower(), path)


def resolve_versions(
    metadata: Metadata, onto_override: str | None, taxo_override: str | None
) -> tuple[str, str]:
    onto_version = onto_override or metadata.version
    if not onto_version:
        raise ValueError(
            "cannot determine ontology version: input has no owl:versionInfo; "
            "pass ONTO_VERSION"
        )
    if not VERSION_RE.fullmatch(onto_version):
        raise ValueError(f"invalid ontology version: {onto_version!r}")

    if taxo_override:
        if not VERSION_RE.fullmatch(taxo_override):
            raise ValueError(f"invalid taxonomy version: {taxo_override!r}")
        return onto_version, taxo_override

    versions = {
        match.group(1)
        for required in metadata.requires
        if (match := re.search(rf"/v({VERSION_PATTERN})/", required))
    }
    if len(versions) == 1:
        return onto_version, versions.pop()
    if not versions:
        raise ValueError(
            "cannot determine taxonomy version: no /vX/ in dcterms:requires; "
            "pass TAXO_VERSION"
        )
    raise ValueError(
        "conflicting taxonomy versions in dcterms:requires: "
        + ", ".join(sorted(versions))
        + "; pass TAXO_VERSION"
    )


def context_aliases(
    metadata: Metadata, onto_version: str, taxo_version: str
) -> list[tuple[str, str]]:
    """Return (alias, IRI) pairs for every vocabulary prefix in the ontology."""
    aliases = {
        prefix: resolve_iri(iri, onto_version, taxo_version)
        for prefix, iri in metadata.prefixes.items()
        if prefix and prefix not in INTERNAL_PREFIXES
    }
    if not aliases:
        raise ValueError("input RDF declares no vocabulary prefixes")

    ordered = [alias for alias in ALIAS_ORDER if alias in aliases]
    ordered += [alias for alias in aliases if alias not in ALIAS_ORDER]
    return [(alias, aliases[alias]) for alias in ordered]


def local_property_names(metadata: Metadata) -> tuple[list[str], list[str]]:
    """Return (local object property names, skipped external IRIs)."""
    target = document_identity(metadata.ontology_iri)
    local: list[str] = []
    external: list[str] = []

    for iri in metadata.object_properties:
        if "#" in iri and document_identity(iri) == target:
            local.append(iri.rsplit("#", 1)[1])
        else:
            external.append(iri)

    unique = list(dict.fromkeys(local))
    if not unique:
        raise ValueError(
            "no owl:ObjectProperty found in the ontology namespace "
            f"{metadata.ontology_iri}# -- check the input RDF namespace"
        )
    return unique, external


def generate_context(
    metadata: Metadata, onto_version: str, taxo_version: str
) -> tuple[str, list[str], list[str]]:
    aliases = context_aliases(metadata, onto_version, taxo_version)
    properties, external = local_property_names(metadata)

    lines = ['{', '    "@context": {']
    for alias, iri in aliases:
        lines.append(f'    \t"{alias}": "{iri}",')

    keys = [f"dfc-b:{name}" for name in properties]
    keys.extend(f"dfc-t:{name}" for name in TECHNICAL_PROPERTIES)
    for index, key in enumerate(keys):
        comma = "," if index < len(keys) - 1 else ""
        lines.append(f'\t\t"{key}": {{')
        lines.append('\t\t\t"@type": "@id"')
        lines.append(f"\t\t}}{comma}")

    lines.append("\t}")
    lines.append("}")
    return "\n".join(lines), properties, external


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate a JSON-LD context from a DFC ontology RDF file"
    )
    parser.add_argument("input", type=Path, help="input RDF file (must end with .rdf)")
    parser.add_argument(
        "output", type=Path, help="output JSON file (must end with .json)"
    )
    parser.add_argument(
        "onto_version",
        nargs="?",
        help="ontology version (default: owl:versionInfo from the input)",
    )
    parser.add_argument(
        "taxo_version",
        nargs="?",
        help="taxonomy version (default: version in dcterms:requires)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.input.suffix.lower() != ".rdf":
        parser.error("input file should end with .rdf")
    if args.output.suffix.lower() != ".json":
        parser.error("output file should end with .json")

    try:
        metadata = parse_metadata(args.input)
        onto_version, taxo_version = resolve_versions(
            metadata, args.onto_version, args.taxo_version
        )
        context, properties, external = generate_context(
            metadata, onto_version, taxo_version
        )
    except (OSError, ValueError, ET.ParseError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    try:
        args.output.write_text(context, encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot write {args.output}: {exc}", file=sys.stderr)
        return 1

    print(
        f"wrote {args.output} "
        f"(ontology v{onto_version}, taxonomy v{taxo_version}, "
        f"{len(properties)} dfc-b properties, {len(external)} external skipped)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
