"""
CakePHP Inflector — full port of Cake\\Utility\\Inflector.

Provides: pluralize, singularize, camelize, underscore, tableize,
classify, humanize, dasherize, slug.

Includes the complete irregular words table and uninflected words list.
"""

from __future__ import annotations

import re
from typing import ClassVar


class Inflector:
    """
    Port of CakePHP's Inflector utility.

    Handles English pluralization/singularization and CakePHP naming
    conventions (CamelCase ↔ underscore, table names ↔ class names).
    """

    # Cache for memoization
    _plural_cache: ClassVar[dict[str, str]] = {}
    _singular_cache: ClassVar[dict[str, str]] = {}

    # -----------------------------------------------------------------------
    # Irregular words (singular → plural)
    # -----------------------------------------------------------------------
    IRREGULARS: ClassVar[dict[str, str]] = {
        "person": "people",
        "man": "men",
        "woman": "women",
        "child": "children",
        "sex": "sexes",
        "move": "moves",
        "zombie": "zombies",
        "goose": "geese",
        "ox": "oxen",
        "mouse": "mice",
        "louse": "lice",
        "tooth": "teeth",
        "foot": "feet",
        "criterion": "criteria",
        "phenomenon": "phenomena",
        "datum": "data",
        "genus": "genera",
        "quiz": "quizzes",
        "corpus": "corpora",
        "penis": "penises",
        "testis": "testes",
        "atlas": "atlases",
        "virus": "viruses",
        "octopus": "octopuses",
        "status": "statuses",
        "alias": "aliases",
        "bus": "buses",
        "campus": "campuses",
        "focus": "foci",
        "fungus": "fungi",
        "cactus": "cacti",
        "stimulus": "stimuli",
        "syllabus": "syllabi",
        "nucleus": "nuclei",
        "radius": "radii",
        "terminus": "termini",
        "appendix": "appendices",
        "index": "indices",
        "matrix": "matrices",
        "vertex": "vertices",
        "analysis": "analyses",
        "basis": "bases",
        "crisis": "crises",
        "diagnosis": "diagnoses",
        "thesis": "theses",
        "parenthesis": "parentheses",
        "synopsis": "synopses",
        "hypothesis": "hypotheses",
        "ellipsis": "ellipses",
        "neurosis": "neuroses",
        "oasis": "oases",
    }

    # Reverse map: plural → singular
    IRREGULARS_REVERSE: ClassVar[dict[str, str]] = {
        v: k for k, v in IRREGULARS.items()
    }

    # -----------------------------------------------------------------------
    # Uninflected words (same in singular and plural)
    # -----------------------------------------------------------------------
    UNINFLECTED: ClassVar[set[str]] = {
        "aircraft", "cannon", "deer", "equipment", "fish",
        "information", "money", "moose", "rice", "series",
        "sheep", "species", "swine", "traffic", "knowledge",
        "advice", "bison", "buffalo", "cattle", "cod", "elk",
        "feedback", "firmware", "furniture", "graffiti", "hardware",
        "headquarters", "homework", "jeans", "luggage", "media",
        "metadata", "news", "offspring", "plankton", "pokemon",
        "police", "premises", "salmon", "scissors", "shrimp",
        "software", "staff", "trout", "tuna", "you",
    }

    # -----------------------------------------------------------------------
    # Pluralization rules (order matters — last match wins)
    # -----------------------------------------------------------------------
    PLURAL_RULES: ClassVar[list[tuple[str, str]]] = [
        (r"$", "s"),
        (r"s$", "s"),
        (r"^(ax|test)is$", r"\1es"),
        (r"(octop|vir)us$", r"\1i"),
        (r"(alias|status)$", r"\1es"),
        (r"(bu|mis|gas)s$", r"\1ses"),
        (r"(buffal|tomat)o$", r"\1oes"),
        (r"([ti])um$", r"\1a"),
        (r"([ti])a$", r"\1a"),
        (r"sis$", "ses"),
        (r"(?:([^f])fe|([lr])f)$", r"\1\2ves"),
        (r"(hive)$", r"\1s"),
        (r"([^aeiouy]|qu)y$", r"\1ies"),
        (r"(x|ch|ss|sh)$", r"\1es"),
        (r"(matr|vert|ind)(?:ix|ex)$", r"\1ices"),
        (r"^(m|l)ouse$", r"\1ice"),
        (r"^(m|l)ice$", r"\1ice"),
        (r"^(ox)$", r"\1en"),
        (r"(quiz)$", r"\1zes"),
    ]

    # -----------------------------------------------------------------------
    # Singularization rules
    # -----------------------------------------------------------------------
    SINGULAR_RULES: ClassVar[list[tuple[str, str]]] = [
        (r"s$", ""),
        (r"(ss)$", r"\1"),
        (r"(news)$", r"\1"),
        (r"([ti])a$", r"\1um"),
        (r"((a)naly|(b)a|(d)iagno|(p)arenthe|(p)rogno|(s)ynop|(t)he)(sis|ses)$",
         r"\1sis"),
        (r"(^analy)(sis|ses)$", r"\1sis"),
        (r"([^f])ves$", r"\1fe"),
        (r"(hive)s$", r"\1"),
        (r"(tive)s$", r"\1"),
        (r"([lr])ves$", r"\1f"),
        (r"([^aeiouy]|qu)ies$", r"\1y"),
        (r"(s)eries$", r"\1eries"),
        (r"(m)ovies$", r"\1ovie"),
        (r"(x|ch|ss|sh)es$", r"\1"),
        (r"^(m|l)ice$", r"\1ouse"),
        (r"(bus)(es)?$", r"\1"),
        (r"(o)es$", r"\1"),
        (r"(shoe)s$", r"\1"),
        (r"(cris|test)(is|es)$", r"\1is"),
        (r"^(a)x[ie]s$", r"\1xis"),
        (r"(octop|vir)(us|i)$", r"\1us"),
        (r"(alias|status)(es)?$", r"\1"),
        (r"^(ox)en", r"\1"),
        (r"(vert|ind)ices$", r"\1ex"),
        (r"(matr)ices$", r"\1ix"),
        (r"(quiz)zes$", r"\1"),
        (r"(database)s$", r"\1"),
    ]

    # -----------------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------------
    def pluralize(self, word: str) -> str:
        """Convert a singular word to its plural form."""
        if not word:
            return word

        lower = word.lower()

        # Check cache
        if lower in self._plural_cache:
            return self._plural_cache[lower]

        # Uninflected
        if lower in self.UNINFLECTED:
            return word

        # Irregulars
        if lower in self.IRREGULARS:
            result = self.IRREGULARS[lower]
            # Preserve original casing
            if word[0].isupper():
                result = result[0].upper() + result[1:]
            self._plural_cache[lower] = result
            return result

        # Apply rules (last matching rule wins)
        result = word
        for pattern, replacement in reversed(self.PLURAL_RULES):
            regex = re.compile(pattern, re.IGNORECASE)
            if regex.search(word):
                result = regex.sub(replacement, word)
                break

        self._plural_cache[lower] = result
        return result

    def singularize(self, word: str) -> str:
        """Convert a plural word to its singular form."""
        if not word:
            return word

        lower = word.lower()

        # Check cache
        if lower in self._singular_cache:
            return self._singular_cache[lower]

        # Uninflected
        if lower in self.UNINFLECTED:
            return word

        # Irregulars (reverse)
        if lower in self.IRREGULARS_REVERSE:
            result = self.IRREGULARS_REVERSE[lower]
            if word[0].isupper():
                result = result[0].upper() + result[1:]
            self._singular_cache[lower] = result
            return result

        # Apply rules
        result = word
        for pattern, replacement in reversed(self.SINGULAR_RULES):
            regex = re.compile(pattern, re.IGNORECASE)
            if regex.search(word):
                result = regex.sub(replacement, word)
                break

        self._singular_cache[lower] = result
        return result

    def camelize(self, word: str) -> str:
        """Convert underscore_separated to CamelCase."""
        return "".join(
            part.capitalize() for part in word.split("_")
        )

    def underscore(self, word: str) -> str:
        """Convert CamelCase to underscore_separated."""
        # Insert underscore before uppercase letters
        s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", word)
        s = re.sub(r"([a-z\d])([A-Z])", r"\1_\2", s)
        return s.replace("-", "_").lower()

    def tableize(self, class_name: str) -> str:
        """
        Convert a class name to a database table name.

        e.g. "ArticlesTag" → "articles_tags"
        """
        return self.pluralize(self.underscore(class_name))

    def classify(self, table_name: str) -> str:
        """
        Convert a table name to a class name.

        e.g. "articles_tags" → "ArticlesTag"
        """
        return self.camelize(self.singularize(table_name))

    def humanize(self, word: str) -> str:
        """
        Convert underscore_separated to Human Readable.

        e.g. "author_id" → "Author"
        """
        result = word.replace("_", " ")
        result = re.sub(r"\bid\b", "", result, flags=re.IGNORECASE)
        return result.strip().title()

    def dasherize(self, word: str) -> str:
        """Convert underscore_separated to dash-separated."""
        return word.replace("_", "-")

    def slug(self, word: str, replacement: str = "-") -> str:
        """Generate a URL-friendly slug."""
        result = re.sub(r"[^\w\s-]", "", word.lower())
        result = re.sub(r"[-\s]+", replacement, result)
        return result.strip(replacement)

    # -----------------------------------------------------------------------
    # CakePHP convention helpers
    # -----------------------------------------------------------------------
    def controller_name(self, model_name: str) -> str:
        """
        Get the controller name for a model.

        e.g. "Article" → "ArticlesController"
        """
        return self.pluralize(model_name) + "Controller"

    def model_name(self, controller_name: str) -> str:
        """
        Get the model name from a controller name.

        e.g. "ArticlesController" → "Article"
        """
        name = controller_name.replace("Controller", "")
        return self.singularize(name)

    def table_class_name(self, model_name: str) -> str:
        """
        Get the Table class name.

        e.g. "Article" → "ArticlesTable"
        """
        return self.pluralize(model_name) + "Table"

    def db_table_name(self, model_name: str) -> str:
        """
        Get the database table name from a model/class name.

        e.g. "ArticlesTable" → "articles"
             "Article" → "articles"
        """
        name = model_name.replace("Table", "")
        return self.tableize(name)

    def template_folder(self, controller_name: str) -> str:
        """
        Get the template folder for a controller.

        e.g. "ArticlesController" → "Articles"
        """
        return controller_name.replace("Controller", "")
