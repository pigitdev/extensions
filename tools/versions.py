"""Which of two versions is the newer one, as PiGit's `version.rs` has it. The two read the same pairs,
contracts/v1/versions.txt."""
import re


def read(version):
    """The numbers of a version with no zeros at the end, and what comes before its release. None for
    what starts with no number."""
    release, _, before = version.strip().lstrip("vV").partition("+")[0].partition("-")
    numbers = release.split(".")
    if not all(re.fullmatch("[0-9]+", one) for one in numbers):
        return None
    numbers = [int(one) for one in numbers]
    while numbers and not numbers[-1]:
        numbers.pop()
    # a release comes after what came before it, and a number before a word
    parts = [(0, int(one), "") if one.isdigit() else (1, 0, one) for one in before.split(".")] if before else []
    return numbers, not parts, parts


def key(version):
    """What versions are sorted by: one that cannot be read comes before each that can."""
    found = read(version)
    return (1, *found) if found else (0, version)
