"""The modify_ scripts, under random and hostile versions of the file they edit.

chezmoi hands a modify_ script the target's current contents on stdin and
writes whatever it prints in their place, so a script that prints nothing
empties the file. These tests hold each script to three rules:

- a JSON object comes out as the object merged with the managed keys, which
  win, and every other key keeps its value;
- anything the script cannot merge comes back byte for byte;
- a second run changes nothing.

FUZZ_SEED fixes the random cases (default 1; `random` picks one and prints
it) and FUZZ_RUNS sets how many each script gets (default 40).
"""

from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.support import HOME_SRC, render


@dataclass
class Script:
    name: str
    source: Path
    # Keys whose managed value replaces the current one whole, without a merge.
    whole: tuple[str, ...] = ()
    # What an empty target becomes, when that is more than the managed keys.
    seeded: tuple[str, ...] = ()
    jsonc: bool = False
    needs: tuple[str, ...] = ("jq",)


SCRIPTS = (
    Script(
        "claude",
        HOME_SRC / "dot_claude/modify_private_settings.json.sh.tmpl",
        whole=("hooks",),
        seeded=("model", "effortLevel", "theme"),
    ),
    Script(
        "claude-work",
        HOME_SRC / "dot_claude-work/modify_private_settings.json.sh.tmpl",
        whole=("hooks",),
        seeded=("model", "effortLevel", "theme"),
    ),
    Script("pi", HOME_SRC / "dot_pi/agent/modify_settings.json.sh.tmpl"),
    Script(
        "vscode",
        HOME_SRC / "dot_config/Code/User/modify_settings.json.sh.tmpl",
        jsonc=True,
        needs=("jq", "node"),
    ),
    Script("obsidian", HOME_SRC / "dot_config/obsidian/modify_obsidian.json"),
)

# Input the script may hand back changed although it cannot merge it. These are
# known faults in modify_obsidian.json, which reads stdin with $(cat): that
# drops NUL bytes and trailing newlines, and jq -c edits each of two values.
KNOWN = {
    ("obsidian", "two values"),
    ("obsidian", "NUL byte"),
    ("obsidian", "top-level array"),
    ("obsidian", "top-level string"),
    ("obsidian", "invalid"),
    ("obsidian", "truncated"),
}

# Input that holds no JSON object. Each must come back as it went in.
UNMERGEABLE = {
    "invalid": b'{"a": 1,, "b"}\n',
    "truncated": b'{"a": {"b": [1, 2\n',
    "two values": b'{"a": 1}\n{"b": 2}\n',
    "top-level array": b"[1, 2, 3]\n",
    "top-level string": b'"settings"\n',
    "NUL byte": b'{"a": "x\x00y"}\n',
}

# Input with nothing in it, which takes the managed keys alone.
EMPTY = {"empty": b"", "whitespace": b" \n\t\n"}


def merge(current: Any, managed: Any) -> Any:
    """jq's `*`: objects merge key by key, anything else takes the right side."""
    if isinstance(current, dict) and isinstance(managed, dict):
        out = dict(current)
        for key, value in managed.items():
            out[key] = merge(current[key], value) if key in current else value
        return out
    return managed


TRICKY = [
    "//",
    "/*",
    "*/",
    ",}",
    ",]",
    '"',
    "\\",
    '\\"',
    "http://a//b",
    "é",
    "😀",
    " ",
    "",
    "\n",
    "{",
    "[1,]",
    "/* x */",
    "\t,\n}",
]


class Fuzz:
    def __init__(self, seed: int) -> None:
        self.r = random.Random(seed)

    def string(self) -> str:
        if self.r.random() < 0.4:
            return self.r.choice(TRICKY) + str(self.r.randint(0, 9))
        return "".join(self.r.choice("abcXYZ_-.:@ /,*") for _ in range(self.r.randint(0, 8)))

    def value(self, depth: int, managed: Any = None) -> Any:
        kind = self.r.randint(0, 7 if depth < 3 else 4)
        if kind == 0:
            return None
        if kind == 1:
            return self.r.choice([True, False])
        if kind == 2:
            return self.r.choice([0, -1, self.r.randint(-(10**6), 10**6), 1.5, 1e300])
        if kind in (3, 4):
            return self.string()
        if kind == 5:
            return [self.value(depth + 1) for _ in range(self.r.randint(0, 4))]
        return self.obj(depth + 1, managed if isinstance(managed, dict) else None)

    def obj(self, depth: int, managed: dict[str, Any] | None) -> dict[str, Any]:
        """An object that reuses some managed keys, at any depth, with any type."""
        keys = [self.string() for _ in range(self.r.randint(0, 5))]
        if managed:
            keys += self.r.sample(list(managed), self.r.randint(0, len(managed)))
        self.r.shuffle(keys)
        return {k: self.value(depth, managed.get(k) if managed else None) for k in keys}

    def text(self, value: Any, jsonc: bool) -> bytes:
        indent = self.r.choice([None, 2, "\t"])
        text = json.dumps(value, ensure_ascii=self.r.random() < 0.5, indent=indent)
        if jsonc and indent is not None:
            text = self.jsonc(text)
        return text.encode()

    def jsonc(self, text: str) -> str:
        """Comments and trailing commas, at line ends, where no string can be."""
        lines = text.split("\n")
        for i in range(len(lines) - 1):
            closes = lines[i + 1].strip().rstrip(",") in ("}", "]")
            opens = lines[i].endswith(("{", "["))
            if closes and not opens and self.r.random() < 0.5:
                lines[i] += ","
            if self.r.random() < 0.2:
                lines[i] += self.r.choice([" // note, }", " /* } , */"])
        return "// settings\n" + "\n".join(lines)


class ModifyScriptTest(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    rendered: dict[str, Path]
    seed: int
    runs: int

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.rendered = {}
        for script in SCRIPTS:
            path = Path(cls._tmp.name) / script.name
            if script.source.name.endswith(".tmpl"):
                path.write_text(render(script.source))
            else:
                shutil.copy(script.source, path)
            cls.rendered[script.name] = path

        seed = os.environ.get("FUZZ_SEED", "1")
        if seed == "random":
            seed = str(random.SystemRandom().randrange(2**32))
            print(f"FUZZ_SEED={seed}")
        cls.seed = int(seed)
        cls.runs = int(os.environ.get("FUZZ_RUNS", "40"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def run_script(self, script: Script, data: bytes) -> bytes:
        result = subprocess.run(
            ["sh", str(self.rendered[script.name])], input=data, capture_output=True, timeout=60
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.strip(), "printed nothing, which empties the file")
        return result.stdout

    def require(self, script: Script) -> None:
        missing = [tool for tool in script.needs if not shutil.which(tool)]
        if missing:
            self.skipTest(f"needs {', '.join(missing)}")

    def managed(self, script: Script) -> dict[str, Any]:
        if script.name == "obsidian":
            return {"frame": "native"}
        text = self.rendered[script.name].read_text()
        block = re.search(
            r"<<'CHEZMOI_MANAGED_SETTINGS'\n(.*?)\nCHEZMOI_MANAGED_SETTINGS", text, re.S
        )
        assert block, script.name
        managed: dict[str, Any] = json.loads(block.group(1))
        return managed

    def test_random_objects_merge(self) -> None:
        for script in SCRIPTS:
            with self.subTest(script=script.name):
                self.require(script)
                self.random_objects_merge(script)

    def random_objects_merge(self, script: Script) -> None:
        managed = self.managed(script)
        fuzz = Fuzz(self.seed)
        for _ in range(self.runs):
            current = fuzz.obj(0, managed)
            data = fuzz.text(current, script.jsonc)
            out = self.run_script(script, data)
            want = merge(current, managed)
            for key in script.whole:
                if key in managed:
                    want[key] = managed[key]
            self.assertEqual(json.loads(out), want, data[:400])
            self.assertEqual(self.run_script(script, out), out, "second run changed it")

    def test_unmergeable_input_comes_back_unchanged(self) -> None:
        for script in SCRIPTS:
            for case, data in UNMERGEABLE.items():
                if (script.name, case) in KNOWN:
                    continue
                with self.subTest(script=script.name, case=case):
                    self.require(script)
                    self.assertEqual(self.run_script(script, data), data)

    def test_empty_target_takes_the_managed_keys(self) -> None:
        for script in SCRIPTS:
            for case, data in EMPTY.items():
                with self.subTest(script=script.name, case=case):
                    self.require(script)
                    managed = self.managed(script)
                    out = json.loads(self.run_script(script, data))
                    self.assertEqual({k: out[k] for k in managed}, managed)
                    self.assertEqual(set(out) - set(managed), set(script.seeded))

    def test_vscode_strips_a_large_file_in_linear_time(self) -> None:
        # The comment stripper once deleted each trailing comma by a regex over
        # its whole output, at every closing bracket: 17 s for 970 KB.
        script = SCRIPTS[3]
        if not all(shutil.which(tool) for tool in script.needs):
            self.skipTest("needs jq and node")
        current = {f"key{i}": {"a": [1, 2, {"b": "x // y"}], "c": "v,"} for i in range(18000)}
        data = Fuzz(self.seed).jsonc(json.dumps(current, indent=2)).encode()
        self.assertGreater(len(data), 2_000_000)
        start = time.monotonic()
        out = self.run_script(script, data)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(json.loads(out), merge(current, self.managed(script)))


if __name__ == "__main__":
    unittest.main()
