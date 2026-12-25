"""CLAUDE.md is loaded in every session: it stays short and points to the sections in docs/."""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
GUIDES = sorted(f"docs/{name}" for name in os.listdir(os.path.join(ROOT, "docs")) if name.endswith(".md"))
LIMIT = 8 * 1024  # bytes; past it, move detail to docs/ instead of raising this


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def sections(path):
    """GitHub's anchor for each heading below the title."""
    return [re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in re.findall(r"^##+ (.+)$", read(path), re.M)]


def links(path):
    """(file, anchor) of each Markdown link to a file here."""
    found = re.findall(r"(?<!`)\[[^\]\[]+\]\((?!https?:)([^)#]*)#?([^)]*)\)(?!`)", read(path))
    return [(target or path, anchor) for target, anchor in found]


class Guides(unittest.TestCase):
    def test_claude_md_stays_short(self):
        self.assertLess(os.path.getsize(os.path.join(ROOT, "CLAUDE.md")), LIMIT)

    def test_claude_md_points_to_every_section(self):
        listed = [(path, anchor) for path in GUIDES for anchor in sections(path)]
        self.assertTrue(listed)
        self.assertEqual(sorted(link for link in links("CLAUDE.md") if link[1]), sorted(listed))

    def test_linked_files_exist(self):
        for path in ("CLAUDE.md", "README.md"):
            for target, _ in links(path):
                with self.subTest(guide=path, target=target):
                    self.assertTrue(os.path.exists(os.path.join(ROOT, target)))

    def test_claude_md_names_every_module(self):
        text = read("CLAUDE.md")
        order = next(line for line in text.splitlines() if line.startswith("Dependencies run one way"))
        for name in sorted(f[:-3] for f in os.listdir(ROOT) if f.endswith(".py")):
            with self.subTest(module=name):
                self.assertIn(f"| `{name}.py` |", text)
                self.assertIn(f"`{name}`", order)


if __name__ == "__main__":
    unittest.main()
