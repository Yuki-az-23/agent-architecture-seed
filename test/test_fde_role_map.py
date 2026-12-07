import copy
import unittest

from scripts import fde_role_map as m


class FdeRoleMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = m.load()

    def test_map_is_valid(self):
        self.assertEqual(m.validate(self.data), [])

    def test_every_roadmap_node_is_mapped_once(self):
        ids = [n["id"] for n in self.data["nodes"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(sorted(ids), sorted(self.data["source"]["node_ids"]))
        self.assertEqual(len(ids), 94)

    def test_every_repo_agent_has_a_charter(self):
        charters = {r["role"] for r in self.data["roles"]["agent_charters"]}
        self.assertEqual(charters, set(m.repo_agents()))

    def test_rendered_document_is_in_sync(self):
        self.assertEqual(m.DOC.read_text(encoding="utf-8"), m.render(self.data))

    def test_validator_rejects_unknown_agent(self):
        bad = copy.deepcopy(self.data)
        bad["nodes"][0]["primary_agent"] = "no-such-agent"
        self.assertTrue(any("no-such-agent" in e for e in m.validate(bad)))

    def test_validator_rejects_dropped_node(self):
        bad = copy.deepcopy(self.data)
        bad["nodes"].pop()
        self.assertTrue(any("coverage mismatch" in e for e in m.validate(bad)))

    def test_validator_rejects_gap_without_proposed_owner(self):
        bad = copy.deepcopy(self.data)
        node = next(n for n in bad["nodes"] if n["agent_fit"] == "gap")
        node["proposed_owner_if_gap"] = ""
        self.assertTrue(any("proposed owner" in e for e in m.validate(bad)))


if __name__ == "__main__":
    unittest.main()
