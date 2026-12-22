import ast
import sys
import unittest
from pathlib import Path

from core import Adapter, Kind, Plugin
from registry import DuplicateNameError, Registry, UnknownNameError, WrongKindError

REGISTRY = Path(__file__).resolve().parents[1] / "registry"

METHODS = {"name": "example", "start": lambda self, context: None, "stop": lambda self: None}
ExampleAdapter = type("ExampleAdapter", (Adapter,), METHODS)
ExamplePlugin = type("ExamplePlugin", (Plugin,), METHODS)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()

    def test_an_adapter_and_a_plugin_can_share_a_name(self):
        self.registry.register(Kind.ADAPTER, "same", ExampleAdapter)
        self.registry.register(Kind.PLUGIN, "same", ExamplePlugin)
        self.assertIsInstance(self.registry.create(Kind.ADAPTER, "same"), ExampleAdapter)
        self.assertIsInstance(self.registry.create(Kind.PLUGIN, "same"), ExamplePlugin)

    def test_each_create_returns_a_new_object(self):
        self.registry.register(Kind.ADAPTER, "one", ExampleAdapter)
        self.assertIsNot(self.registry.create(Kind.ADAPTER, "one"), self.registry.create(Kind.ADAPTER, "one"))

    def test_a_duplicate_name_is_refused_and_the_first_stays(self):
        other = type("OtherAdapter", (Adapter,), METHODS)
        self.registry.register(Kind.ADAPTER, "one", ExampleAdapter)
        with self.assertRaisesRegex(DuplicateNameError, "adapter 'one'"):
            self.registry.register(Kind.ADAPTER, "one", other)
        self.assertIsInstance(self.registry.create(Kind.ADAPTER, "one"), ExampleAdapter)

    def test_an_unknown_name_lists_the_names_of_its_kind(self):
        self.registry.register(Kind.PLUGIN, "one", ExamplePlugin)
        self.registry.register(Kind.PLUGIN, "two", ExamplePlugin)
        self.registry.register(Kind.ADAPTER, "other", ExampleAdapter)
        with self.assertRaises(UnknownNameError) as caught:
            self.registry.create(Kind.PLUGIN, "missing")
        self.assertEqual(str(caught.exception), "unknown plugin 'missing'; registered: 'one', 'two'")

    def test_a_factory_that_returns_the_wrong_kind_is_refused(self):
        cases = [
            (Kind.ADAPTER, ExamplePlugin, "adapter 'one' returned type ExamplePlugin"),
            (Kind.PLUGIN, ExampleAdapter, "plugin 'one' returned type ExampleAdapter"),
            (Kind.PLUGIN, lambda: None, "plugin 'one' returned type NoneType"),
        ]
        for kind, factory, message in cases:
            with self.subTest(message=message):
                registry = Registry()
                registry.register(kind, "one", factory)
                with self.assertRaisesRegex(WrongKindError, message):
                    registry.create(kind, "one")

    def test_two_registries_share_no_entries(self):
        self.registry.register(Kind.ADAPTER, "one", ExampleAdapter)
        with self.assertRaisesRegex(UnknownNameError, "adapter 'one'; registered: none"):
            Registry().create(Kind.ADAPTER, "one")

    def test_registry_imports_only_the_standard_library_and_core(self):
        for path in REGISTRY.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names = [node.module]
                else:
                    continue
                for name in names:
                    self.assertIn(name.split(".")[0], sys.stdlib_module_names | {"core", "registry"}, path.name)


if __name__ == "__main__":
    unittest.main()
