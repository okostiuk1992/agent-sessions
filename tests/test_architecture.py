"""Imports between this project's modules run one way: each module imports only lower layers."""
import ast
import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
LAYERS = {"common": 0, "harness": 1, "repos": 1, "github": 1, "alerts": 1, "startup": 1, "memc": 2, "state": 2, "web": 3, "sessions": 4}


def imports(module):
    with open(os.path.join(ROOT, f"{module}.py")) as f:
        tree = ast.parse(f.read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield node.module.split(".")[0]


class ImportDirection(unittest.TestCase):
    def test_every_module_has_a_layer(self):
        modules = {f[:-3] for f in os.listdir(ROOT) if f.endswith(".py")}
        self.assertEqual(modules, set(LAYERS))

    def test_modules_import_only_lower_layers(self):
        for module, layer in LAYERS.items():
            for name in imports(module):
                if name in LAYERS:
                    with self.subTest(module=module, imports=name):
                        self.assertLess(LAYERS[name], layer, f"{module} imports {name}")


if __name__ == "__main__":
    unittest.main()
