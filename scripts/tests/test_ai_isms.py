from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

SCRIPT = Path(__file__).resolve().parents[2] / "home" / "dot_local" / "bin" / "executable_ai-isms"


def load() -> ModuleType:
    """Import the deployed script, which has no .py extension."""
    loader = importlib.machinery.SourceFileLoader("ai_isms", str(SCRIPT))
    spec = importlib.util.spec_from_loader("ai_isms", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    # No __pycache__ beside the script, where chezmoi would deploy it.
    writes, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = writes
    return module


ai = load()

FILLER = "the model wrote a sentence about rendering and compilers here "


def sample(model: str, prompt: str, text: str) -> Any:
    return ai.Sample(model, model, prompt, text)


class CleaningTest(unittest.TestCase):
    def test_markdown_keeps_prose_only(self) -> None:
        text = "---\ntitle: X\n---\nKeep this.\n\n```c\nint drop;\n```\n$x^2$ and `code` [link](http://a)"
        cleaned = ai.clean_markdown(text)
        self.assertIn("Keep this.", cleaned)
        self.assertIn("link", cleaned)
        for gone in ("title", "drop", "x^2", "code", "http"):
            self.assertNotIn(gone, cleaned)

    def test_latex_drops_comments_maths_and_references(self) -> None:
        text = (
            "Prose \\emph{term} \\cite{key} $x$ % comment\n\\begin{figure}hidden\\end{figure} end"
        )
        words = ai.clean_latex(text).split()
        self.assertEqual(words, ["Prose", "term", "end"])


class NgramTest(unittest.TestCase):
    def test_ngrams_stop_at_sentence_ends(self) -> None:
        grams = ai.ngrams("Plain words. Next one")
        self.assertIn("plain words", grams)
        self.assertNotIn("words next", grams)

    def test_curly_apostrophes_match_straight_ones(self) -> None:
        self.assertIn("it's", ai.ngrams("It\u2019s here"))

    def test_stopword_only_phrases_are_ineligible(self) -> None:
        self.assertFalse(ai.is_eligible("of the"))
        self.assertTrue(ai.is_eligible("at its core"))


class ScoringTest(unittest.TestCase):
    def test_log_odds_sign_follows_overuse(self) -> None:
        self.assertGreater(ai.log_odds_z(50, 1000, 1, 1000, 51, 2000), 0)
        self.assertLess(ai.log_odds_z(1, 1000, 50, 1000, 51, 2000), 0)

    def test_log_odds_survives_a_word_absent_from_both(self) -> None:
        self.assertAlmostEqual(ai.log_odds_z(0, 1000, 0, 50000, 0, 51000), 0, delta=0.5)

    def test_entry_regex_matches_inflections(self) -> None:
        pattern = ai.entry_regex({"word": "leverage"})
        self.assertTrue(pattern.search("by leveraging it"))
        self.assertTrue(ai.entry_regex({"word": "at its core"}).search("At its core, x"))
        explicit = ai.entry_regex({"word": "utilize", "pattern": "\\butili[sz]"})
        self.assertTrue(explicit.search("we utilise"))


class CandidateTest(unittest.TestCase):
    def setUp(self) -> None:
        # About one use of "crucial" per 20 words, which clears Z_ADD; the
        # prior shrinks each word toward the pooled rate, so a weak signal would not.
        self.user: Counter[str] = ai.ngrams(FILLER * 200 + " tapestry ")
        self.samples = [
            sample(model, f"prompt {i}", (FILLER + "a rich tapestry and a crucial step. ") * 10)
            for i, model in enumerate(["m1", "m2", "m1", "m2"])
        ]

    def test_overused_word_absent_from_user_is_proposed(self) -> None:
        found = [c["word"] for c in ai.find_candidates(self.samples, self.user, [], [])]
        self.assertIn("crucial", found)

    def test_word_the_user_writes_is_never_proposed(self) -> None:
        user = ai.ngrams(FILLER * 200 + " crucial crucial crucial ")
        found = [c["word"] for c in ai.find_candidates(self.samples, user, [], [])]
        self.assertNotIn("crucial", found)

    def test_word_under_one_prompt_is_not_proposed(self) -> None:
        samples = [sample("m1", "p", FILLER * 3)] * 3 + [
            sample("m2", "only", FILLER + "crucial " * 20)
        ]
        found = [c["word"] for c in ai.find_candidates(samples, self.user, [], [])]
        self.assertNotIn("crucial", found)

    def test_listed_and_rejected_words_are_skipped(self) -> None:
        entries = [{"word": "crucial"}]
        found = [c["word"] for c in ai.find_candidates(self.samples, self.user, entries, [])]
        self.assertNotIn("crucial", found)
        self.assertNotIn("crucial step", found)
        found = [c["word"] for c in ai.find_candidates(self.samples, self.user, [], ["crucial"])]
        self.assertNotIn("crucial", found)

    def test_prune_keeps_the_shorter_phrase(self) -> None:
        kept = ai.prune([{"word": "crucial step", "z": 6.0}, {"word": "crucial", "z": 5.0}])
        self.assertEqual([c["word"] for c in kept], ["crucial"])


class WikiTest(unittest.TestCase):
    OLD = "lead\n==A==\nold line in section a\n===B===\nunchanged line in b\n"

    def test_reports_new_and_changed_sections(self) -> None:
        new = self.OLD.replace(
            "old line in section a", "old line in section a\na brand new line of guidance"
        ) + ("==C==\nanother brand new section body\n")
        changes = {c["section"]: c for c in ai.wiki_changes(self.OLD, new)}
        self.assertEqual(changes["A"]["added"], ["a brand new line of guidance"])
        self.assertTrue(changes["C"]["new"])
        self.assertNotIn("A > B", changes)

    def test_plain_strips_markup(self) -> None:
        line = "'''Bold''' [[Page|text]] {{tmpl}}<ref>cite</ref>"
        self.assertEqual(ai.wiki_plain(line), "Bold text")


class DataFileTest(unittest.TestCase):
    def test_entries_round_trip_one_per_line(self) -> None:
        entries = [{"word": "delve", "added": "2026-07-09"}, {"word": "robust"}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ai-isms.json"
            ai.save_entries(path, entries)
            self.assertEqual(ai.load_entries(path), entries)
            self.assertEqual(len(path.read_text().splitlines()), 6)


if __name__ == "__main__":
    unittest.main()
