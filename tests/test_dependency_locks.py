"""The Python dependencies are locked: every transitive package pinned with sha256 hashes.

Each example's requirements.in lists its direct dependencies; scripts/lock_deps.sh (uv pip compile
--universal --generate-hashes) writes requirements.txt with everything they pull in, for every platform
and Python 3.10+. Installs use --require-hashes, so pip refuses a package whose hash does not match.
These checks need no network.
"""
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LOCKED = ["quickstart/python", "alert-bot", "daily-brief", "tests"]
PIN = re.compile(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?==([^\s;\\]+)")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(text: str) -> dict[str, str]:
    return {norm(m[1]): m[2] for line in text.splitlines() if (m := PIN.match(line.strip()))}


def requirements(lock: str) -> list[str]:
    """The requirement blocks of a lock file: a pin line plus its continuation lines."""
    blocks, current = [], None
    for line in lock.splitlines():
        if PIN.match(line):
            current = [line]
            blocks.append(current)
        elif current is not None and line.startswith("    --hash="):
            current.append(line)
        else:
            current = None
    return ["\n".join(b) for b in blocks]


@pytest.mark.parametrize("folder", LOCKED)
def test_every_locked_package_has_hashes(folder):
    lock = (ROOT / folder / "requirements.txt").read_text()
    assert "uv pip compile" in lock and "--generate-hashes" in lock, "regenerate with scripts/lock_deps.sh"
    blocks = requirements(lock)
    assert len(blocks) > 5, "a lock lists every transitive package, not only the direct ones"
    for block in blocks:
        assert re.search(r"--hash=sha256:[0-9a-f]{64}", block), f"no hash: {block.splitlines()[0]}"
    assert not re.search(r"^\s*-[re] ", lock, re.M), "a lock includes no other file"


@pytest.mark.parametrize("folder", LOCKED)
def test_lock_matches_the_direct_pins(folder):
    direct = pins((ROOT / folder / "requirements.in").read_text())
    locked = pins((ROOT / folder / "requirements.txt").read_text())
    assert direct, "requirements.in pins its direct dependencies exactly"
    for name, version in direct.items():
        assert locked.get(name) == version, f"{name}=={version} in requirements.in, run scripts/lock_deps.sh"


def test_tests_pin_what_the_mcp_package_ships():
    deps = tomllib.loads((ROOT / "mcp-server/pyproject.toml").read_text())["project"]["dependencies"]
    tested = pins((ROOT / "tests/requirements.in").read_text())
    assert pins("\n".join(deps)).items() <= tested.items()


def test_examples_share_one_x402_version():
    versions = {pins((ROOT / f / "requirements.txt").read_text())["x402"] for f in LOCKED}
    assert len(versions) == 1, versions


def test_every_pip_install_requires_hashes():
    files = [ROOT / "README.md", *ROOT.glob("*/README.md"), *ROOT.glob(".github/workflows/*.yml")]
    installs = [(f.relative_to(ROOT), line.strip()) for f in files for line in f.read_text().splitlines()
                if re.search(r"pip install .*-r ", line)]
    assert installs, "the READMEs and CI install from requirements files"
    for path, line in installs:
        assert "--require-hashes" in line, f"{path}: {line}"


PAYMENT_STACK = {"x402", "eth-account", "eth-keys", "eth-keyfile", "eth-utils", "eth-abi", "eth-hash", "eth-rlp",
                 "rlp", "hexbytes", "pycryptodome", "web3", "httpx"}


def test_mcp_package_pins_its_payment_stack_exactly():
    # The published wheel runs in the process that holds the private key: everything that handles the key,
    # signs or sends a payment is pinned to the version tested here, not only the direct dependencies.
    deps = tomllib.loads((ROOT / "mcp-server/pyproject.toml").read_text())["project"]["dependencies"]
    assert all("==" in d for d in deps), [d for d in deps if "==" not in d]
    shipped = pins("\n".join(deps))
    assert PAYMENT_STACK <= shipped.keys(), PAYMENT_STACK - shipped.keys()
    locked = pins((ROOT / "tests/requirements.txt").read_text())
    for name, version in shipped.items():
        assert locked.get(name) == version, f"{name}=={version} is not the tested (locked) version"
