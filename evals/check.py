"""Validate the distribution and fixtures, without sending prompts to a model."""
import json
import re
from pathlib import Path

import yaml

root = Path(__file__).resolve().parents[1]
common = {"android-debugger", "anti-overfit-reviewer", "diagnosing-bugs",
          "grilling", "handoff", "technical-solution-design"}
optional = {"agent-cli-delegation-partner", "route-lock-guardian", "trellis-task-contract"}
seen = set()
for entry in sorted(root.rglob("SKILL.md")):
    if entry.relative_to(root).parts[0].startswith("."):
        continue
    text = entry.read_text(encoding="utf-8")
    front, body = text.removeprefix("---\n").split("\n---\n", 1)
    assert text.startswith("---\n") and body.strip(), entry
    meta = yaml.safe_load(front)
    name = meta["name"]
    assert name not in seen and name in common | optional, entry
    seen.add(name)
    assert isinstance(meta["description"], str) and meta["description"].strip(), entry
    assert meta.keys() <= {"name", "description", "license", "metadata",
                           "argument-hint", "disable-model-invocation"}, entry
    if "disable-model-invocation" in meta:
        assert isinstance(meta["disable-model-invocation"], bool), entry
    if "argument-hint" in meta:
        assert isinstance(meta["argument-hint"], str), entry
    for target in re.findall(r'\]\(([^)# ]+)', body):
        if "://" not in target:
            path = (entry.parent / target).resolve()
            assert path.is_relative_to(entry.parent) and path.is_file(), (entry, target)
    for script in re.findall(r'\bscripts/[\w.-]+\.(?:py|sh)\b', body):
        assert (entry.parent / script).is_file(), (entry, script)
assert seen == common | optional, seen
cases = json.loads((root / "evals/cases.json").read_text(encoding="utf-8"))
assert len({row[0] for row in cases}) == len(cases) >= 10
for prompt, old, current in cases:
    assert prompt.strip() and set(current) <= seen, prompt
    assert set(old) <= seen | {"grill-me", "anti-overfit-collaboration"}, prompt
print(f"{len(seen)} skills, {len(cases)} routing fixtures validated")
