#!/usr/bin/env python3
"""Regression tests for scripts/context-generator.py.

Run directly:
    python3 scripts/test_context_generator.py -v

Or with unittest discovery:
    python3 -m unittest discover -s scripts -p 'test_*.py' -v
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "context-generator.py"
RDF = ROOT / "src" / "DFC_BusinessOntology.rdf"
CONTEXT_201 = ROOT / "context" / "context_2.0.1.json"

FULL_MODEL_NS = "https://w3id.org/dfc/ontology/DFC_FullModel.owl#"
BUSINESS_NS = "https://w3id.org/dfc/ontology/v2.0.1/src/DFC_BusinessOntology.owl#"
TECHNICAL_NS = "https://w3id.org/dfc/ontology/v2.0.1/src/DFC_TechnicalOntology.owl#"
DC_NS = "http://purl.org/dc/elements/1.1/"
ONTOSEC_NS = "http://www.semanticweb.org/ontologies/2008/11/OntologySecurity.owl#"
VCARD_NS = "http://www.w3.org/2006/vcard/ns#"
ICALTZD_NS = "http://www.w3.org/2002/12/cal/icaltzd#"

# Serialisation-only prefixes that must never leak into the context.
INTERNAL_PREFIXES = (
    "owl",
    "rdf",
    "xml",
    "xsd",
    "xsp",
    "protege",
    "swrl",
    "swrlb",
    "vann",
)

EXPECTED_LOCAL_PROPERTY_COUNT = sum(
    key.startswith("dfc-b:")
    for key in json.loads(CONTEXT_201.read_text())["@context"]
)


def run_generator(input_path, *version_args):
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "context.json"
        result = subprocess.run(
            [sys.executable, str(SCRIPT), str(input_path), str(output), *version_args],
            capture_output=True,
            text=True,
        )
        contents = output.read_text(encoding="utf-8") if output.exists() else None
        return result, contents


def run_generator_on(contents, *version_args):
    """Write ``contents`` to a temporary .rdf file and run the generator."""
    with tempfile.NamedTemporaryFile(
        "w", suffix=".rdf", delete=False, encoding="utf-8"
    ) as handle:
        handle.write(contents)
        path = Path(handle.name)
    try:
        return run_generator(path, *version_args)
    finally:
        path.unlink()


class ContextGeneratorTests(unittest.TestCase):
    def test_explicit_versions_match_committed_context(self):
        result, contents = run_generator(RDF, "2.0.1", "2.0.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(contents, CONTEXT_201.read_text(encoding="utf-8"))

    def test_versions_default_to_rdf_metadata(self):
        result, contents = run_generator(RDF)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(contents, CONTEXT_201.read_text(encoding="utf-8"))

    def test_ontology_aliases_use_https(self):
        result, contents = run_generator(RDF)
        self.assertEqual(result.returncode, 0, result.stderr)
        context = json.loads(contents)["@context"]
        self.assertEqual(context["dfc"], FULL_MODEL_NS)
        self.assertEqual(context["dfc-b"], BUSINESS_NS)
        self.assertEqual(context["dfc-t"], TECHNICAL_NS)
        # Taxonomy aliases keep the scheme declared in the ontology.
        self.assertEqual(
            context["dfc-m"],
            "http://w3id.org/dfc/taxonomies/v2.0.0/measures.rdf#",
        )
        self.assertEqual(
            sum(key.startswith("dfc-b:") for key in context),
            EXPECTED_LOCAL_PROPERTY_COUNT,
        )

    def test_dc_alias_matches_dc_elements_namespace(self):
        result, contents = run_generator(RDF)
        self.assertEqual(result.returncode, 0, result.stderr)
        context = json.loads(contents)["@context"]
        # A trailing '#' would mint .../1.1/#title instead of .../1.1/title.
        self.assertEqual(context["dc"], DC_NS)

    def test_ontosec_alias_is_preserved(self):
        """Removing ontosec broke dependent applications once; never again."""
        result, contents = run_generator(RDF)
        self.assertEqual(result.returncode, 0, result.stderr)
        context = json.loads(contents)["@context"]
        self.assertIn("ontosec", context)
        self.assertEqual(context["ontosec"], ONTOSEC_NS)

    def test_vcard_alias_is_exposed(self):
        """vCard attributes must be usable on Organization/Agent/Person."""
        result, contents = run_generator(RDF)
        self.assertEqual(result.returncode, 0, result.stderr)
        context = json.loads(contents)["@context"]
        self.assertEqual(context["vcard"], VCARD_NS)

    def test_icaltzd_alias_is_exposed(self):
        """occursAt ranges over icaltzd:Vevent, so the namespace must resolve."""
        result, contents = run_generator(RDF)
        self.assertEqual(result.returncode, 0, result.stderr)
        context = json.loads(contents)["@context"]
        self.assertEqual(context["icaltzd"], ICALTZD_NS)

    def test_internal_prefixes_are_not_exposed(self):
        result, contents = run_generator(RDF)
        self.assertEqual(result.returncode, 0, result.stderr)
        context = json.loads(contents)["@context"]
        for prefix in INTERNAL_PREFIXES:
            self.assertNotIn(prefix, context, f"{prefix} leaked into the context")

    def test_new_prefix_in_ontology_appears_in_context(self):
        extended = RDF.read_text(encoding="utf-8").replace(
            "<rdf:RDF ",
            '<rdf:RDF xmlns:testv="http://example.org/testv#" ',
            1,
        )
        result, contents = run_generator_on(extended)
        self.assertEqual(result.returncode, 0, result.stderr)
        context = json.loads(contents)["@context"]
        self.assertEqual(context["testv"], "http://example.org/testv#")

    def test_namespace_is_taken_from_input(self):
        relocated = RDF.read_text(encoding="utf-8").replace(
            "w3id.org/dfc/ontology", "example.org/ontology"
        )
        result, contents = run_generator_on(relocated, "2.0.1", "2.0.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        context = json.loads(contents)["@context"]
        self.assertEqual(
            context["dfc-b"],
            "https://example.org/ontology/v2.0.1/src/DFC_BusinessOntology.owl#",
        )
        self.assertEqual(
            context["dfc-t"],
            "https://example.org/ontology/v2.0.1/src/DFC_TechnicalOntology.owl#",
        )
        self.assertEqual(
            context["dfc"],
            "https://example.org/ontology/DFC_FullModel.owl#",
        )
        self.assertEqual(
            sum(key.startswith("dfc-b:") for key in context),
            EXPECTED_LOCAL_PROPERTY_COUNT,
        )

    def test_version_overrides_only_change_the_requested_versions(self):
        result, contents = run_generator(RDF, "2.0.2", "2.0.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        context = json.loads(contents)["@context"]
        self.assertIn("/v2.0.2/", context["dfc-b"])
        self.assertIn("/v2.0.2/", context["dfc-t"])
        self.assertIn("/v2.0.0/", context["dfc-m"])
        self.assertNotIn("/v2.0.2/", context["dfc-m"])

    def test_fails_when_no_local_object_properties_are_found(self):
        no_local = RDF.read_text(encoding="utf-8").replace(
            "https://w3id.org/dfc/ontology/src/DFC_BusinessOntology.owl#",
            "https://example.org/other.owl#",
        )
        result, contents = run_generator_on(no_local, "2.0.1", "2.0.0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(contents)
        self.assertIn("no owl:ObjectProperty", result.stderr)


if __name__ == "__main__":
    unittest.main()
