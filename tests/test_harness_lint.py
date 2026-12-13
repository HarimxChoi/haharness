"""Config and claims lint: every rule has a failing case, and path ownership is checked against all small cases."""
import copy
import importlib.util
import itertools
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TEMPLATE = REPO / "templates" / "project" / "auto"
sys.path.insert(0, str(TEMPLATE / "harness"))
spec = importlib.util.spec_from_file_location("harness_lint", TEMPLATE / "harness" / "harness_lint.py")
harness_lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness_lint)


def lane(name: str, *writes: str) -> dict:
    return {"id": name, "job": "x", "writes": list(writes)}


GOOD = {"schema": "harness.v1", "agents": {"default": "x"}, "reviewers": {}, "protected": ["docs/prereg"],
        "lanes": [lane("a", "src/a"), lane("b", "src/b")], "why_split": "a and b share no files",
        "resources": {"gpus": [0], "slots": {"license": 1}}, "limits": {"parallel": 2},
        "checks": [{"id": "tests", "stage": 1, "run": "x", "inputs": ["src"]},
                   {"id": "review", "stage": 2, "ask": "x", "by": "r", "inputs": ["src"]}]}
CLAIM = {"id": "c", "status": "supported", "run_ids": ["j/a1"]}


class HarnessLintTests(unittest.TestCase):
    def found(self, edit: object = None, claims: list[dict] | None = None) -> str:
        config = copy.deepcopy(GOOD)
        if edit:
            edit(config)
        return "\n".join(harness_lint.problems(config, claims, [{"run_id": "j/a1", "ok": True}, {"run_id": "k/a1", "ok": False}]))

    def test_good_config_passes(self) -> None:
        self.assertEqual(self.found(claims=[CLAIM]), "")
        self.assertEqual(self.found(lambda s: s["checks"].pop()), "")  # reviews are optional

    def test_similar_names_do_not_overlap(self) -> None:
        self.assertEqual(self.found(lambda s: s["lanes"][0].update(writes=["src/bc", "evaluation", "docs/prereg-notes"])), "")

    def test_each_rule_fails(self) -> None:
        cases = {
            "expected harness.v1": lambda s: s.update(schema="v0"),
            "name at least one": lambda s: s.update(lanes=[]),
            "every lane its own id": lambda s: s["lanes"][1].update(id="a"),
            "why_split": lambda s: s.update(why_split=" "),
            "'eval/x.py' is protected": lambda s: s["lanes"][0].update(writes=["eval/x.py"]),
            "'docs' is protected": lambda s: s["lanes"][0].update(writes=["docs"]),
            "'Harness/Verify.py' is protected": lambda s: s["lanes"][0].update(writes=["Harness/Verify.py"]),
            "'harness\\verify.py' is protected": lambda s: s["lanes"][0].update(writes=["harness\\verify.py"]),
            "both write": lambda s: s["lanes"][1].update(writes=["./src/a/model.py"]),
            "writes '../x'": lambda s: s["lanes"][0].update(writes=["../x"]),
            "writes '/etc'": lambda s: s["lanes"][0].update(writes=["/etc"]),
            "writes 'src/*'": lambda s: s["lanes"][0].update(writes=["src/*"]),
            "writes 'None'": lambda s: s["lanes"][0].update(writes=[]),
            "job: fill in": lambda s: s["lanes"][0].update(job="<fill in: x>"),
            "parallel: use a number": lambda s: s["limits"].update(parallel=0),
            "license: use a number": lambda s: s["resources"]["slots"].update(license=0),
            "list the GPU numbers": lambda s: s["resources"].update(gpus=["0"]),
            "resources.gpu: not known": lambda s: s["resources"].update(gpu=1),
            "agent 'big' is not in agents": lambda s: s["lanes"][0].update(agent=["default", "big"]),
            "agents.default: give": lambda s: s["agents"].update(default=""),
            "share: '../x'": lambda s: s.update(share=["../x"]),
            "share: 'eval/data' is protected": lambda s: s.update(share=["eval/data"]),
            "cannot review its own": lambda s: s["reviewers"].update(a="x"),
            "every check its own id": lambda s: s["checks"][1].update(id="tests"),
            "give either run": lambda s: s["checks"][0].update(ask="x", by="r"),
            "needs by and inputs": lambda s: s["checks"][1].update(by=""),
            "plan_runs: list": lambda s: s.update(plan_runs=[" "]),
            "later stage than every command": lambda s: s["checks"][1].update(stage=1),
            "input '../x'": lambda s: s["checks"][0].update(inputs=["../x"]),
        }
        for expected, edit in cases.items():
            with self.subTest(expected):
                self.assertIn(expected, self.found(edit))

    def test_claims_need_evidence(self) -> None:
        cases = {
            "supported without": {"run_ids": []}, "not a finished run": {"run_ids": ["k/a1"]}, "status must be": {"status": "proven"},
            "is not in harness.json": {"check": "nope"}, "compare needs metric": {"compare": {"metric": "loss"}},
        }
        for expected, edit in cases.items():
            with self.subTest(expected):
                self.assertIn(expected, self.found(claims=[{**CLAIM, **edit}]))

    def test_ownership_matches_file_model_on_all_small_cases(self) -> None:
        """Compare the path rule with a model that lists the files each lane could touch."""
        files = ["/".join(p) for p in itertools.product("ab", repeat=3)]
        paths = ["/".join(p) for n in (1, 2, 3) for p in itertools.product("ab", repeat=n)]
        touch = {p: {f for f in files if f == p or f.startswith(p + "/")} for p in paths}
        pairs = list(itertools.combinations_with_replacement(paths, 2))
        for first, second in itertools.product(pairs, paths):
            swarm = {"lanes": [lane("x", *first), lane("y", second)], "why_split": "test"}
            shared = (touch[first[0]] | touch[first[1]]) & touch[second]
            flagged = any("both write" in p for p in harness_lint.lane_problems(swarm))
            self.assertEqual(flagged, bool(shared), (first, second))


if __name__ == "__main__":
    unittest.main()
